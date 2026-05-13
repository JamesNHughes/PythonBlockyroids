# Blockyroids (Construct → pygame) mechanics checklist

This file is a working parity checklist distilled from the Construct 2 event sheets.

## Implemented (native port)

### Rendering
- Fixed logical canvas: 1280×720, scaled/letterboxed to window.

### Core gameplay
- Ship movement: rotate, thrust, wrap, max speed.
- Ship fire: beam types 0–4, gun types 0–2, bullet caps.
- Hyperspace cooldown + invulnerability.
- Asteroids: big/med/small split + HP values.
- Score + extra life thresholds.
- UFO scheduling from score thresholds + simple firing.
- Heartbeat thump timing.

### PowerUps (from `construct_src/Event sheets/BRoids_GameScreen1_Events.xml`)
- Spawn chance: 20% on *small asteroid destroyed* (random 0..4 == 3), only if no other powerup on screen.
- PowerUp movement: speed 30, wrap, TTL ~16s (15s wait + 1s fade).
- PowerUp HP: 6; shooting it reduces HP; on HP<=0 awards 2000 points.
- Pickup sound: `powerup-3.ogg`.
- While powerup exists: forcefield loop sound `force-field-very-low-end.ogg`.
- Mode table:
  - 0: shots=8, beam=0, dmg=1, gun=0, shipAnim=0
  - 1: shots=8, beam=0, dmg=1, gun=1, shipAnim=1
  - 2: shots=6, beam=2, dmg=3, gun=0, shipAnim=0
  - 3: shots=6, beam=2, dmg=3, gun=1, shipAnim=1
  - 4: shots=3, beam=1, dmg=8, gun=0, shipAnim=0
  - 5: shots=3, beam=1, dmg=8, gun=1, shipAnim=1
  - 6: shots=40, beam=3, dmg=8, gun=1, shipAnim=1
  - 7: shots=100, beam=4, dmg=16, gun=2, shipAnim=1
  - 8: store current shots cap, then shots=10
  - 9: store current shots cap, then shots=40

## Pending
- Full wave/difficulty tuning from remaining event groups.
- UFO AI parity (movement patterns, accuracy ramps, drones/looping tags).
- UI/spritefont exactness + intro/instructions screens parity.
- PowerUp transform ship animation parity (`ShipM1` / `ShipC1`) if required.
