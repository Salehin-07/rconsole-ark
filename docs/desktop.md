# Desktop (experimental)

A graphical Linux desktop inside an **Alpine** VM, used from the browser on a phone, tablet or PC. New in
1.12.0-alpha. The console, terminals and file manager work exactly as before.

## Use it

1. `vm install alpine` (if you have none).
2. `vm setup gui` once, or open **menu > Desktop** and press **Install**.
3. Press **Turn on** (or type `gui on`).
4. **Turn off** (or `gui off`) when you are done.

| Command | Does |
| --- | --- |
| `gui [status] [vm]` | Installed, running, viewers |
| `gui on [vm]` | Start the desktop, then open `/gui` |
| `gui off [vm]` | Stop it and free its memory (open programs are closed) |

## What you get

A dark desktop with its own wallpaper and icons: Openbox (windows and right-click menu), a tint2 panel (Apps button,
launchers, running windows, clock), the rofi app search, PCManFM (files and desktop icons), Mousepad (editor) and
LXTerminal. Install any other graphical program with `apk add`; it appears in **Apps**. The look is written once into
`/root/.config`, so your own changes stay. Delete `/root/.config/rconsole-gui-v2` to get the defaults back.
If you installed the first 1.12.0-alpha desktop (IceWM), press **Install** again.

The desktop resizes to your browser window. On a phone:
tap to click, long press to right-click, and the bar has Keyboard, Esc, Tab, Ctrl, Alt and Clipboard. The arrow button
hides the bar to give the desktop the whole screen.

## Cost

Off, it runs nothing. Installed, it takes disk space in the VM (and in repo storage or backups of that VM).
On, it needs memory and CPU like any desktop: on a 512 MB free instance keep programs small and do not
expect a web browser to fit. It runs at a lower CPU priority than the server, with no video acceleration or sound.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `RCONSOLE_GUI` | `1` | `0` removes the desktop for everybody |
| `RCONSOLE_GUI_IDLE_MIN` | `15` | Turns off after this many minutes with no viewer (`0` never) |
| `RCONSOLE_GUI_MAX` | `2` | Desktops at once on the server |

## Security

No network port is opened. The screen travels over a Unix socket inside that VM and then the console's own
logged-in websocket, so you only ever see your own VMs.
