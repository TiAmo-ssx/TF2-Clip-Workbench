use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashMap},
    error::Error,
    fs, io,
};
use tf_demo_parser::demo::{
    data::{DemoTick, UserInfo},
    gamevent::GameEvent,
    message::{
        Message, MessageType,
        packetentities::{EntityId, PacketEntitiesMessage, UpdateType},
    },
    packet::stringtable::StringTableEntry,
    parser::{MessageHandler, handler::BorrowMessageHandler},
    sendprop::{SendPropIdentifier, SendPropValue},
    vector::{Vector, VectorXY},
};
use tf_demo_parser::{Demo, DemoParser, ParserState};

const LOCAL_XY: SendPropIdentifier =
    SendPropIdentifier::new("DT_TFLocalPlayerExclusive", "m_vecOrigin");
const OTHER_XY: SendPropIdentifier =
    SendPropIdentifier::new("DT_TFNonLocalPlayerExclusive", "m_vecOrigin");
const LOCAL_Z: SendPropIdentifier =
    SendPropIdentifier::new("DT_TFLocalPlayerExclusive", "m_vecOrigin[2]");
const OTHER_Z: SendPropIdentifier =
    SendPropIdentifier::new("DT_TFNonLocalPlayerExclusive", "m_vecOrigin[2]");
const LOCAL_YAW: SendPropIdentifier =
    SendPropIdentifier::new("DT_TFLocalPlayerExclusive", "m_angEyeAngles[1]");
const OTHER_YAW: SendPropIdentifier =
    SendPropIdentifier::new("DT_TFNonLocalPlayerExclusive", "m_angEyeAngles[1]");
const TF_ORIGIN: SendPropIdentifier = SendPropIdentifier::new("DT_TFPlayer", "m_vecOrigin");
const TEAM: SendPropIdentifier = SendPropIdentifier::new("DT_BaseEntity", "m_iTeamNum");
const CLASS: SendPropIdentifier = SendPropIdentifier::new("DT_TFPlayerClassShared", "m_iClass");
const HEALTH: SendPropIdentifier = SendPropIdentifier::new("DT_BasePlayer", "m_iHealth");
const LIFE_STATE: SendPropIdentifier = SendPropIdentifier::new("DT_BasePlayer", "m_lifeState");

#[derive(Default)]
struct Player {
    xy: Option<(f32, f32)>,
    z: Option<f32>,
    yaw: Option<f32>,
    team: Option<i64>,
    class: Option<i64>,
    health: Option<i64>,
    life_state: Option<i64>,
}

impl Player {
    fn update(&mut self, property: SendPropIdentifier, value: &SendPropValue) {
        match property {
            LOCAL_XY | OTHER_XY => {
                if let Ok(position) = VectorXY::try_from(value) {
                    self.xy = Some((position.x, position.y));
                }
            }
            TF_ORIGIN => {
                if let Ok(position) = Vector::try_from(value) {
                    self.xy = Some((position.x, position.y));
                    self.z = Some(position.z);
                }
            }
            LOCAL_Z | OTHER_Z => self.z = f32::try_from(value).ok(),
            LOCAL_YAW | OTHER_YAW => self.yaw = f32::try_from(value).ok(),
            TEAM => self.team = i64::try_from(value).ok(),
            CLASS => self.class = i64::try_from(value).ok(),
            HEALTH => self.health = i64::try_from(value).ok(),
            LIFE_STATE => self.life_state = i64::try_from(value).ok(),
            _ => {}
        }
    }

    fn snapshot(&self, entity: EntityId, user: Option<&UserInfo>) -> Option<Value> {
        let (x, y) = self.xy?;
        if self.life_state != Some(0) || !matches!(self.team, Some(2 | 3)) {
            return None;
        }
        let entity = u32::from(entity);
        let id = user.map(|user| u16::from(user.player_info.user_id));
        let name = user
            .map(|user| user.player_info.name.clone())
            .unwrap_or_else(|| format!("#{entity}"));
        Some(json!({
            "id": id, "entity": entity, "name": name, "team": self.team,
            "class": self.class, "health": self.health, "x": x, "y": y, "z": self.z, "yaw": self.yaw,
        }))
    }
}

#[derive(Default)]
struct ReplayState {
    stv: bool,
    local_slot: u32,
    interval: f32,
    players: BTreeMap<EntityId, Player>,
    users: HashMap<EntityId, UserInfo>,
    entity_tick: Option<u32>,
    events: Vec<Value>,
}

impl ReplayState {
    fn entity_packet(
        &mut self,
        packet: &PacketEntitiesMessage,
        tick: DemoTick,
        parser: &ParserState,
    ) {
        self.entity_tick = Some(tick.into());
        if packet.delta.is_none() {
            self.players.clear();
        }
        for id in &packet.removed_entities {
            self.players.remove(id);
        }
        for entity in &packet.entities {
            if matches!(entity.update_type, UpdateType::Leave | UpdateType::Delete) {
                self.players.remove(&entity.entity_index);
                continue;
            }
            if !entity.in_pvs
                || parser
                    .server_classes
                    .get(usize::from(entity.server_class))
                    .is_none_or(|class| class.name.as_str() != "CTFPlayer")
            {
                continue;
            }
            let player = self.players.entry(entity.entity_index).or_default();
            if entity.update_type == UpdateType::Enter {
                *player = Player::default();
                for prop in entity.props(parser) {
                    player.update(prop.identifier, &prop.value);
                }
            } else {
                for prop in &entity.props {
                    player.update(prop.identifier, &prop.value);
                }
            }
        }
    }

    fn player_name(&self, id: u16) -> Option<&str> {
        self.users
            .values()
            .find(|user| user.player_info.user_id == id)
            .map(|user| user.player_info.name.as_str())
    }
}

struct ReplayAnalyser {
    start: u32,
    end: u32,
    state: ReplayState,
}

impl MessageHandler for ReplayAnalyser {
    type Output = ReplayState;

    fn does_handle(message: MessageType) -> bool {
        matches!(
            message,
            MessageType::PacketEntities | MessageType::GameEvent | MessageType::ServerInfo
        )
    }

    fn handle_string_entry(
        &mut self,
        table: &str,
        index: usize,
        entry: &StringTableEntry,
        _: &ParserState,
    ) {
        if table == "userinfo"
            && let Ok(Some(user)) = UserInfo::parse_from_string_table(
                index as u16,
                entry.text.as_ref().map(|text| text.as_ref()),
                entry.extra_data.as_ref().map(|extra| extra.data.clone()),
            )
        {
            self.state.users.insert(user.entity_id, user);
        }
    }

    fn handle_message(&mut self, message: &Message, tick: DemoTick, parser: &ParserState) {
        match message {
            Message::ServerInfo(info) => {
                self.state.interval = info.interval_per_tick;
                self.state.stv = info.stv;
                self.state.local_slot = u32::from(info.player_slot) + 1;
            }
            Message::PacketEntities(packet) => self.state.entity_packet(packet, tick, parser),
            Message::GameEvent(message) => match &message.event {
                GameEvent::PlayerDeath(event)
                    if (self.start..=self.end).contains(&u32::from(tick))
                        && event.death_flags & 0x20 == 0 =>
                {
                    self.state.events.push(json!({
                        "tick": tick,
                        "killer": event.attacker,
                        "killer_name": self.state.player_name(event.attacker),
                        "victim": event.user_id,
                        "victim_name": self.state.player_name(event.user_id),
                        "weapon": event.weapon.to_string(),
                    }));
                }
                GameEvent::PlayerDisconnect(event) => {
                    if let Some((&id, _)) = self
                        .state
                        .users
                        .iter()
                        .find(|(_, user)| user.player_info.user_id == event.user_id)
                    {
                        self.state.players.remove(&id);
                        self.state.users.remove(&id);
                    }
                }
                _ => {}
            },
            _ => {}
        }
    }

    fn into_output(self, _: &ParserState) -> Self::Output {
        self.state
    }
}

impl BorrowMessageHandler for ReplayAnalyser {
    fn borrow_output(&self, _: &ParserState) -> &Self::Output {
        &self.state
    }
}

fn main() -> Result<(), Box<dyn Error>> {
    const USAGE: &str = "Usage: tf2-position-replay demo.dem start_tick end_tick";
    let mut args = std::env::args_os().skip(1);
    let path = args.next().ok_or(USAGE)?;
    let start = args
        .next()
        .ok_or(USAGE)?
        .to_str()
        .ok_or(USAGE)?
        .parse::<u32>()?;
    let end = args
        .next()
        .ok_or(USAGE)?
        .to_str()
        .ok_or(USAGE)?
        .parse::<u32>()?;
    let views = match args.next() {
        Some(flag) if flag == "--views" => true,
        None => false,
        _ => return Err(USAGE.into()),
    };
    if start >= end || args.next().is_some() {
        return Err(USAGE.into());
    }
    let bytes = fs::read(path)?;
    let demo = Demo::new(&bytes);
    let handler = ReplayAnalyser {
        start,
        end,
        state: ReplayState::default(),
    };
    let (header, mut ticker) =
        DemoParser::new_with_analyser(demo.get_stream(), handler).ticker()?;
    if header.game.trim_end_matches('\0') != "tf" {
        return Err("Not a Team Fortress 2 demo".into());
    }
    let mut frames = Vec::new();
    let mut spans = BTreeMap::<u16, Vec<[u32; 2]>>::new();
    let mut previous = None;
    let mut next = start;
    while let Some(step) = ticker.next()? {
        let tick = u32::from(step.tick);
        if tick > i32::MAX as u32 {
            continue;
        }
        if tick > end {
            // Sign-on packets can initially use absolute server ticks, prior to the
            // playback clock resetting to zero.
            if !frames.is_empty() || previous.is_some() {
                break;
            }
            continue;
        }
        let state = step.state;
        if state.entity_tick != Some(tick) || tick < next {
            continue;
        }
        if views {
            for (entity, player) in &state.players {
                if player.xy.is_none() || player.z.is_none() || player.life_state != Some(0)
                    || !matches!(player.team, Some(2 | 3)) {
                    continue;
                }
                if let Some(user) = state.users.get(entity) {
                    let ranges = spans.entry(user.player_info.user_id.into()).or_default();
                    match ranges.last_mut() {
                        Some(range) if Some(range[1]) == previous && tick - range[1] <= 16 => range[1] = tick,
                        _ => ranges.push([tick, tick]),
                    }
                }
            }
            previous = Some(tick);
            next = tick.saturating_add(1);
            continue;
        }
        let players: Vec<_> = state
            .players
            .iter()
            .filter_map(|(&entity, player)| player.snapshot(entity, state.users.get(&entity)))
            .collect();
        frames.push(json!({"tick": tick, "players": players}));
        let cadence = if state.interval.is_finite() && state.interval > 0.0 {
            (1.0 / (16.0 * state.interval)).round().max(1.0) as u32
        } else {
            4
        };
        next = tick.saturating_add(cadence);
    }
    let state = ticker.into_state();
    if views {
        serde_json::to_writer(io::stdout().lock(), &json!({
            "stv": state.stv, "slot": state.local_slot, "spans": spans,
        }))?;
        return Ok(());
    }
    if frames.is_empty()
        || frames
            .iter()
            .all(|frame| frame["players"].as_array().is_none_or(Vec::is_empty))
    {
        return Err("No visible player positions found in the selected ticks".into());
    }
    if !state.interval.is_finite() || state.interval <= 0.0 {
        return Err("The Demo does not provide a valid tick interval".into());
    }
    serde_json::to_writer(
        io::stdout().lock(),
        &json!({
            "map": header.map,
            "recorder": header.nick,
            "interval": state.interval,
            "start": start,
            "end": end,
            "frames": frames,
            "events": state.events,
        }),
    )?;
    Ok(())
}
