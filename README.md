# XFCE Sprout Pet

Self-contained desktop pet for Linux Mint XFCE. It includes Seedy's idle PNG plus a full spritesheet for walk, jump, fall, and idle emotes.

Run:

```sh
sh run.sh
```

It requires GTK 3 Python bindings, which are normally included with Linux Mint XFCE. If needed:

```sh
sudo apt install python3-gi gir1.2-gtk-3.0
```

For animated frames, the spritesheet is a WebP file. Most Mint/Ubuntu desktops already load WebP via gdk-pixbuf. If Seedy stays on a single static pose and the terminal prints a spritesheet warning, install WebP support:

```sh
sudo apt install libgdk-pixbuf2.0-bin webp-pixbuf-loader
```

(or your distro’s equivalent gdk-pixbuf WebP loader).

The window is genuinely transparent on XFCE with compositing enabled.

All pets run in one manager process. Launching `run.sh` again forwards a spawn
request to the existing manager, so additional pets do not create additional
Python/GTK processes.

## Controls

- **Left click** — hop / bounce
- **Left click + drag** — pick up and throw (keeps momentum on release)
- **Right click** — open the context menu
  - **Gravity** — toggle gravity on or off
  - **Set physics multiplier...** — adjust movement speed and acceleration from 0.1x to 5.0x
  - **Global settings...** — change gravity, physics, size percentage, and Seedy collision for all current and future pets
  - **Experiments...** — enable optional global chaos modes (saved for future launches)
  - **Spawn Seedys...** — choose how many pets to launch
  - **Explode** — push all pets away from the mouse pointer
  - **Kill this Seedy** — close the selected pet
  - **Kill all Seedys** — close every Seedy instance
  - **Kill all Seedys but this one** — close every other Seedy instance
  - **Detonate all Seedys** — push every Seedy in a random direction
- **Move the mouse near a resting Seedy** — it turns its head to look at the pointer
- **Idle** — blinks, and every so often waves, snacks, codes on a tiny laptop, or cheers

## Default settings

Out of the box (no `~/.config/seedy/settings.json` yet), Seedy starts with:

| Setting | Default |
| --- | --- |
| Gravity | on |
| Physics multiplier | 1.0x |
| Size | 150% |
| Seedy collision | on |
| Zoomies (experiment) | on |
| Mitosis cap | 20 |
| Every other experiment | off |

Anything you change in **Global settings...** or **Experiments...** is saved to
`~/.config/seedy/settings.json` and overrides these defaults. Delete that file to
go back to the defaults.

## Experiments

Experiments apply to all current and future Seedys. All of them are off by default except **Zoomies**. Open
**Experiments...** from any Seedy's right-click menu to enable them:

- **Movement** — Zoomies, Mouse force (attract or repel), and Afterimages.
- **Social** — Flock together, follow the oldest active Seedy, or take synchronized Dance breaks.
- **World** — Screen wrap, Moon jumps (35% gravity), and Bouncy walls. Screen wrap wins at the left and right edges.
- **Chaos** — Party mode, Mitosis (auto-spawning up to a configurable cap), and Quantum shuffle.

Use **Disable all experiments** in that dialog to reset the whole playground.

### Twenty more experiments

The expanded lab also includes twenty extra toggles:

1. **Wind tunnel** — changing crosswinds push the cast sideways.
2. **Reverse gravity** — the ceiling becomes the launch pad.
3. **Ice rink** — landing preserves sideways momentum.
4. **Sticky floor** — landing aggressively removes sideways momentum.
5. **Bumblebee** — random little flight impulses.
6. **Hyperdrive** — 1.8× simulation speed.
7. **Bullet time** — 0.4× simulation speed.
8. **Conga line** — each Seedy follows the previous one.
9. **Tag game** — one chases while the others flee.
10. **Shy Seedys** — nearby pets steer away from the pointer.
11. **Sumo mode** — collisions become automatic and much stronger.
12. **Wobble** — gentle side-to-side sway.
13. **Ghost mode** — semi-transparent Seedys.
14. **Tremor** — a tiny, chaotic visual shake.
15. **Meteor shower** — periodic downward velocity blasts.
16. **Portal hop** — individual random teleports.
17. **UFO beam** — periodically lifts one Seedy to the top.
18. **Freeze frame** — short global time-stops.
19. **Improv night** — shared surprise emotes.
20. **Vortex** — a swirling force around the screen center.

## Animations

Locomotion and reactions are driven by physics:

| State | Animation |
|-------|-----------|
| Standing still | Idle blink |
| Sliding on the floor | Walk left / right |
| Hop or rising | Jump |
| Fast fall | Fall / tumble |
| Hard landing or fast throw | Dizzy or spin |
| After a hop lands | Cheer |
| Random idle | Wave, eat, or code |
| Standing still, mouse nearby | Turns head to look at the pointer (8 directions) |
