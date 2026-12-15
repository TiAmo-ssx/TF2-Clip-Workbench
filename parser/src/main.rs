mod airborne;

use airborne::AirborneTracker;
use const_fnv1a_hash::fnv1a_hash_str_64;
use serde_json::{Value, json};
use std::{collections::HashMap, error::Error, fs, io};
use tf_demo_parser::demo::{
    data::DemoTick,
    gamevent::GameEvent,
    message::{Message, MessageType, packetentities::EntityId},
    packet::stringtable::StringTableEntry,
    parser::{
        MessageHandler,
        analyser::{Analyser, MatchState, UserId},
        handler::BorrowMessageHandler,
    },
};
use tf_demo_parser::{Demo, DemoParser, ParserState};

#[derive(Default)]
struct ClipAnalyser {
    base: Analyser,
    classes: HashMap<u16, u16>,
    deaths: Vec<Value>,
    boundaries: Vec<Value>,
    event_order: u32,
    airborne: AirborneTracker,
}

impl ClipAnalyser {
    fn player_entity(&self, user: u16, state: &ParserState) -> Option<EntityId> {
        self.base
            .borrow_output(state)
            .users
            .get(&UserId::from(user))
            .map(|info| info.entity_id)
    }
}

impl MessageHandler for ClipAnalyser {
    type Output = (MatchState, Vec<Value>, Vec<Value>);

    fn does_handle(message_type: MessageType) -> bool {
        message_type == MessageType::PacketEntities || Analyser::does_handle(message_type)
    }

    fn handle_string_entry(
        &mut self,
        table: &str,
        index: usize,
        entry: &StringTableEntry,
        state: &ParserState,
    ) {
        self.base.handle_string_entry(table, index, entry, state);
    }

    fn handle_message(&mut self, message: &Message, tick: DemoTick, state: &ParserState) {
        if let Message::PacketEntities(packet) = message {
            self.airborne.packet(packet, tick, state);
            return;
        }
        self.base.handle_message(message, tick, state);
        let Message::GameEvent(message) = message else {
            return;
        };
        self.event_order += 1;
        match &message.event {
            GameEvent::PlayerSpawn(event) => {
                if (1..=9).contains(&event.class) {
                    self.classes.insert(event.user_id, event.class);
                } else {
                    self.classes.remove(&event.user_id);
                }
                self.boundaries.push(json!({
                    "user": event.user_id, "tick": tick, "order": self.event_order,
                }));
            }
            GameEvent::PlayerDisconnect(event) => {
                self.classes.remove(&event.user_id);
                if let Some(id) = self.player_entity(event.user_id, state) {
                    self.airborne.forget(id);
                }
                self.boundaries.push(json!({
                    "user": event.user_id, "tick": tick, "order": self.event_order,
                }));
            }
            GameEvent::PlayerTeam(event) if event.team != event.old_team => {
                self.classes.remove(&event.user_id);
                if let Some(id) = self.player_entity(event.user_id, state) {
                    self.airborne.forget(id);
                }
                self.boundaries.push(json!({
                    "user": event.user_id, "tick": tick, "order": self.event_order,
                }));
            }
            GameEvent::PlayerDeath(event) => {
                let definition = state
                    .event_definitions
                    .get(usize::from(message.event_type_id));
                let has = |name| {
                    definition
                        .and_then(|def| def.get_entry(fnv1a_hash_str_64(name)))
                        .is_some()
                };
                let event_entity =
                    (event.victim_ent_index > 0).then(|| EntityId::from(event.victim_ent_index));
                let user_entity = self.player_entity(event.user_id, state);
                let victim = match (event_entity, user_entity) {
                    (Some(event_id), Some(user_id)) if event_id != user_id => None,
                    (event_id, user_id) => event_id.or(user_id),
                };
                let victim_airborne = victim.and_then(|id| self.airborne.victim(id, tick));
                self.deaths.push(json!({
                    "order": self.event_order,
                    "tick": tick,
                    "killer": event.attacker,
                    "victim": event.user_id,
                    "assister": (event.assister > 0 && event.assister < 16384).then_some(event.assister),
                    "weapon": event.weapon.to_string(),
                    "weapon_log": has("weapon_logclassname").then(|| event.weapon_log_class_name.to_string()),
                    "weapon_def": has("weapon_def_index").then_some(event.weapon_def_index),
                    "custom": has("customkill").then_some(event.custom_kill),
                    "crit": has("crit_type").then_some(event.crit_type),
                    "damage": has("damagebits").then_some(event.damage_bits),
                    "death_flags": has("death_flags").then_some(event.death_flags),
                    "game_streak": has("kill_streak_total").then_some(event.kill_streak_total),
                    "killer_class": self.classes.get(&event.attacker),
                    "victim_class": self.classes.get(&event.user_id),
                    "victim_airborne": victim_airborne,
                    "airborne_source": victim_airborne.map(|_| "player_flags"),
                }));
            }
            _ => {}
        }
    }

    fn into_output(self, state: &ParserState) -> Self::Output {
        (self.base.into_output(state), self.deaths, self.boundaries)
    }
}

fn main() -> Result<(), Box<dyn Error>> {
    let path = std::env::args_os()
        .nth(1)
        .ok_or("Usage: tf2-clip-parser demo.dem")?;
    let bytes = fs::read(path)?;
    let demo = Demo::new(&bytes);
    let (header, (state, deaths, boundaries)) =
        DemoParser::new_with_analyser(demo.get_stream(), ClipAnalyser::default()).parse()?;
    if header.game.trim_end_matches('\0') != "tf" {
        return Err("Not a Team Fortress 2 demo".into());
    }
    serde_json::to_writer(
        io::stdout().lock(),
        &json!({
            "format": 3,
            "header": header,
            "users": state.users,
            "deaths": deaths,
            "boundaries": boundaries,
            "intervalPerTick": state.interval_per_tick,
        }),
    )?;
    Ok(())
}
