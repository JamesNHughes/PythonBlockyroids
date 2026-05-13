# Blockyroids — Help & Controls

## Controls

### Ship Controls (during gameplay)

| Key(s)                        | Action                        |
|-------------------------------|-------------------------------|
| **Left Arrow** / **A**        | Rotate left                   |
| **Right Arrow** / **D**       | Rotate right                  |
| **Up Arrow** / **W**          | Thrust forward                |
| **Space**                     | Fire                          |
| **H** / **Left Shift** / **Right Shift** | Hyperspace jump    |
| **Escape**                    | Quit to desktop               |

### Display

| Key | Action                          |
|-----|---------------------------------|
| **1** | Toggle fullscreen / windowed  |

> `1` is disabled during initials entry to avoid interfering with typing.

---

## Screen Navigation

| Screen            | Key(s)                              | Result                              |
|-------------------|-------------------------------------|-------------------------------------|
| **Title**         | Any key                             | Start game                          |
| **Title**         | Escape                              | Quit to desktop                     |
| **Game Over**     | Any key                             | Proceed to high scores              |
| **High Scores**   | Any key                             | Return to title                     |

### Entering Initials

When you qualify for the top-10 high-score table:

| Key                          | Action                              |
|------------------------------|-------------------------------------|
| Type letters / numbers       | Enter initials (up to 3 characters) |
| **Backspace**                | Delete last character               |
| **Enter** / **Numpad Enter** | Confirm and save                    |
| **Escape**                   | Confirm and save (skip entry)       |

---

## Gameplay

### Objective

Destroy blockyroids and UFOs to score points. Survive as long as possible.
All objects (ship, bullets, blockyroids, UFOs) wrap around the screen edges.

### Blockyroids

Large blockyroids split into 2 medium blockyroids when destroyed.
Medium blockyroids split into 2 small blockyroids.
Small blockyroids are destroyed outright — and may spawn a power-up.

### UFOs

- **Big UFO** — appears periodically once you reach 1,000 points (stops spawning after 40,000 points).
- **Small UFO** — appears periodically from 10,000 points onwards. More dangerous and worth more.

### Hyperspace

Instantly teleports the ship to a random position on screen.
Grants 1 second of invulnerability on arrival. Has a 2-second cooldown.

### Respawning

After losing a life, the ship respawns at a random position with 3 seconds of invulnerability (flashing).

---

## Scoring

| Target                   | Points  |
|--------------------------|---------|
| Large asteroid           | 20      |
| Medium asteroid          | 50      |
| Small asteroid           | 100     |
| Big UFO                  | 200     |
| Small UFO                | 1,000   |
| Power-up (destroyed)     | 2,000   |

**Extra life** — awarded every **10,000 points**.

Score wraps back to 0 after 9,999,999.

---

## Power-Ups

A power-up has a ~20% chance to appear when a small asteroid is destroyed (only one can exist on screen at a time).

- Drifts around the screen and wraps edges.
- Disappears after ~16 seconds.
- **Fly through it** to pick it up and upgrade your weapon.
- **Shoot it** (6 hits) to destroy it for 2,000 points instead.

### Weapon Modes

Power-ups cycle through 10 weapon configurations:

| Mode | Bullet Cap | Beam Type | Damage | Gun Layout |
|------|-----------|-----------|--------|------------|
| 0    | 8         | Standard  | 1      | Single     |
| 1    | 8         | Standard  | 1      | Twin       |
| 2    | 6         | Wide      | 3      | Single     |
| 3    | 6         | Wide      | 3      | Twin       |
| 4    | 3         | Heavy     | 8      | Single     |
| 5    | 3         | Heavy     | 8      | Twin       |
| 6    | 40        | Heavy     | 8      | Twin       |
| 7    | 100       | Mega      | 16     | Spread     |
| 8    | +10 cap boost (temporary)          |
| 9    | +40 cap boost (temporary)          |

---

## High Scores

The top 10 scores are saved to `highscores.json` next to the executable (or next to the project folder when running from source). Scores persist between sessions.
