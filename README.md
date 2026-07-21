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
  - **Spawn Seedys...** — choose how many pets to launch
  - **Explode** — push all pets away from the mouse pointer
  - **Kill this Seedy** — close the selected pet
  - **Kill all Seedys** — close every Seedy instance
  - **Kill all Seedys but this one** — close every other Seedy instance
  - **Detonate all Seedys** — push every Seedy in a random direction
- **Idle** — blinks, and every so often waves, snacks, codes on a tiny laptop, or cheers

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
