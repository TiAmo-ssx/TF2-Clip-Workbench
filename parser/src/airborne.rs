use std::collections::HashMap;
use tf_demo_parser::ParserState;
use tf_demo_parser::demo::{
    data::DemoTick,
    message::packetentities::{EntityId, PacketEntitiesMessage, UpdateType},
    sendprop::SendPropIdentifier,
};

const FLAGS: SendPropIdentifier = SendPropIdentifier::new("DT_BasePlayer", "m_fFlags");
const LIFE_STATE: SendPropIdentifier = SendPropIdentifier::new("DT_BasePlayer", "m_lifeState");
const WATER_LEVEL: SendPropIdentifier = SendPropIdentifier::new("DT_TFPlayer", "m_nWaterLevel");
const LOCAL_WATER_LEVEL: SendPropIdentifier =
    SendPropIdentifier::new("DT_LocalPlayerExclusive", "m_nWaterLevel");
const FL_ONGROUND: i64 = 1 << 0;
const MAX_SNAPSHOT_AGE: u32 = 6;

#[derive(Default)]
pub struct AirborneTracker {
    players: HashMap<EntityId, PlayerMovement>,
}

#[derive(Default)]
struct PlayerMovement {
    flags: Option<i64>,
    life_state: Option<i64>,
    water_level: Option<i64>,
    last_alive: Option<(u32, bool)>,
}

impl AirborneTracker {
    pub fn packet(&mut self, packet: &PacketEntitiesMessage, tick: DemoTick, state: &ParserState) {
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
            if state
                .server_classes
                .get(usize::from(entity.server_class))
                .is_none_or(|class| class.name.as_str() != "CTFPlayer")
            {
                continue;
            }
            let player = self.players.entry(entity.entity_index).or_default();
            if entity.update_type == UpdateType::Enter {
                *player = PlayerMovement::default();
                for prop in entity.props(state) {
                    player.set(prop.identifier, i64::try_from(&prop.value).ok());
                }
            } else {
                for prop in &entity.props {
                    player.set(prop.identifier, i64::try_from(&prop.value).ok());
                }
            }
        }

        // A delta packet can omit an unchanged entity. Its final state carries forward
        // until it leaves the recorded client's visibility or the next full snapshot.
        for player in self.players.values_mut() {
            if player.life_state == Some(0) {
                let swimming = player.water_level.is_some_and(|level| level >= 2);
                player.last_alive = player
                    .flags
                    .map(|flags| (tick.into(), flags & FL_ONGROUND == 0 && !swimming));
            }
        }
    }

    pub fn victim(&self, id: EntityId, tick: DemoTick) -> Option<bool> {
        let (sample_tick, airborne) = self.players.get(&id)?.last_alive?;
        (u32::from(tick).checked_sub(sample_tick)? <= MAX_SNAPSHOT_AGE).then_some(airborne)
    }

    pub fn forget(&mut self, id: EntityId) {
        self.players.remove(&id);
    }
}

impl PlayerMovement {
    fn set(&mut self, identifier: SendPropIdentifier, value: Option<i64>) {
        match identifier {
            FLAGS => self.flags = value,
            LIFE_STATE => self.life_state = value,
            WATER_LEVEL | LOCAL_WATER_LEVEL => self.water_level = value,
            _ => {}
        }
    }
}
