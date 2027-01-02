# Desktop (experimental)

A graphical Linux desktop inside an **Alpine** VM, used from the browser on a phone, tablet or PC. New in
1.12.0-alpha. The console, terminals and file manager work exactly as before.

## Two desktops

| | Phone | PC |
| --- | --- | --- |
| Made for | Touch, small screens (in the spirit of sxmo) | Mouse and keyboard |
| Looks like | One app fills the screen, a big menu and a bottom bar | Windows, panel, wallpaper, desktop icons |
| Programs | XTerm, nnn (files), nano | PCManFM, Mousepad, LXTerminal, rofi |
| Weight | Lighter: no desktop process, no GTK apps, 16-bit colour | Heavier |

## Use it

1. `vm install alpine` (if you have none).
2. `vm setup gui` once, or open **menu > Desktop** and press **Install**. Your screen decides which desktop you get;
   choose yourself with `vm setup gui phone`, `vm setup gui pc` or `vm setup gui all`.
3. Press **Turn on** (or type `gui on`, `gui on phone`, `gui on pc`).
4. **Turn off** (or `gui off`) when you are done.

| Command | Does |
| --- | --- |
| `gui [status] [vm]` | Installed, running, viewers |
| `gui on [phone\|pc] [vm]` | Start or switch the desktop, then open `/gui` |
| `gui off [vm]` | Stop it and free its memory (open programs are closed) |

Only one desktop runs per VM. The **⇄** button switches between them (open programs close).

## On a phone

It starts with a terminal. The bar at the bottom has **Menu** (terminal, files, editor, open windows, all apps), **>_** for a new terminal and
**✕** to close the app on screen. Tap to click, long press to right-click. The browser bar above has Keyboard, Esc,
Tab, Ctrl, Alt and Clipboard, and can be hidden. In Files (nnn), tap an entry to select it and Enter to open.

## On a PC

Openbox windows with a right-click menu, a panel (Apps, launchers, running windows, clock), desktop icons. Your own
changes in `/root/.config` stay; delete `/root/.config/rconsole-gui-v2` to get the defaults back.

## If it feels slow

Most of the delay is the distance to the server and the host's CPU. Use a host region near you (for Bangladesh,
Singapore), use the phone desktop, and close programs you don't need. A free instance has very little CPU.

## Cost

Off, it runs nothing. Installed, it takes disk space in the VM (and in repo storage or backups of that VM).
On, it needs memory and CPU like any desktop: on a 512 MB free instance keep programs small and do not
expect a web browser to fit. There is no video acceleration or sound.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `RCONSOLE_GUI` | `1` | `0` removes the desktop for everybody |
| `RCONSOLE_GUI_IDLE_MIN` | `15` | Turns off after this many minutes with no viewer (`0` never) |
| `RCONSOLE_GUI_MAX` | `2` | Desktops at once on the server |

## Security

No network port is opened. The screen travels over a Unix socket inside that VM and then the console's own
logged-in websocket, so you only ever see your own VMs.
