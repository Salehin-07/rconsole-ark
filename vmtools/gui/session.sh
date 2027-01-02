# Runs inside the VM. $1 = seconds without a viewer before the desktop closes (0 = never), $2 = phone or pc.
share=/usr/local/share/rconsole-gui
d=/tmp/.rconsole-gui
rm -rf "$d"; mkdir -p "$d" /tmp/.X11-unix || exit 1
chmod 700 "$d"; rm -f /tmp/.X71-lock /tmp/.X11-unix/X71
export DISPLAY=:71 XDG_RUNTIME_DIR="$d" GTK_THEME=Adwaita:dark

# First start only: the look. Everything lands in /root and stays yours to change.
c=/root/.config
mode=${2:-pc}
if [ "$mode" = pc ] && [ ! -e "$c/rconsole-gui-v2" ]; then
  mkdir -p /root/.themes/Rconsole/openbox-3 /root/Desktop "$c/openbox" "$c/tint2" "$c/rofi" \
           "$c/gtk-3.0" "$c/pcmanfm/default" "$c/libfm" "$c/lxterminal"
  cp "$share/themerc" /root/.themes/Rconsole/openbox-3/themerc
  cp "$share/menu.xml" "$c/openbox/menu.xml"
  cp "$share/tint2rc" "$c/tint2/tint2rc"
  cp "$share/apps.rasi" "$c/rofi/theme.rasi"
  printf 'configuration { show-icons: true; icon-theme: "Adwaita"; }\n@theme "%s"\n' "$c/rofi/theme.rasi" > "$c/rofi/config.rasi"
  sed -e 's|<name>Clearlooks</name>|<name>Rconsole</name>|' -e 's|<size>[0-9]*</size>|<size>11</size>|g' /etc/xdg/openbox/rc.xml > "$c/openbox/rc.xml"
  printf '[Settings]\ngtk-theme-name=Adwaita\ngtk-application-prefer-dark-theme=1\ngtk-icon-theme-name=Adwaita\ngtk-font-name=Sans 10\n' > "$c/gtk-3.0/settings.ini"
  printf '[*]\nwallpaper_mode=crop\nwallpaper=%s\ndesktop_bg=#0d1021\ndesktop_fg=#ffffff\ndesktop_shadow=#000000\ndesktop_font=Sans 10\nshow_wm_menu=1\nshow_documents=0\nshow_trash=0\nshow_mounts=0\n' "$share/wallpaper.jpg" > "$c/pcmanfm/default/desktop-items-0.conf"
  printf '[config]\nquick_exec=1\nsingle_click=1\n[ui]\nbig_icon_size=48\n' > "$c/libfm/libfm.conf"
  printf '[general]\nfontname=Monospace 11\nbgcolor=rgb(20,23,38)\nfgcolor=rgb(228,231,251)\nhidemenubar=true\nhidescrollbar=true\n' > "$c/lxterminal/lxterminal.conf"
  cp "$share/terminal.desktop" "$share/files.desktop" "$share/editor.desktop" /root/Desktop/
  rm -f /root/Desktop/Terminal.desktop /root/Desktop/Files.desktop /root/Desktop/Editor.desktop
  : > "$c/rconsole-gui-v2"
fi

depth=24; [ "$mode" = phone ] && depth=16          # half the pixels data to encode and send
Xvnc :71 -rfbunixpath "$d/rfb.sock" -rfbport -1 -SecurityTypes None -nolisten tcp -nolisten local \
     -geometry 1280x720 -depth "$depth" -AcceptSetDesktopSize -AlwaysShared -MaxDisconnectionTime "$1" &
x=$!
trap 'kill $x 2>/dev/null' TERM INT
i=0
while [ ! -S "$d/rfb.sock" ]; do
  kill -0 $x 2>/dev/null || exit 1
  i=$((i+1)); [ $i -gt 120 ] && { kill $x; exit 1; }
  sleep 0.25 2>/dev/null || sleep 1
done
if [ "$mode" = phone ]; then
  # Every window fills the screen without title bars; the bar at the bottom does the rest.
  sed -e 's|</applications>|<application type="normal"><decor>no</decor><maximized>yes</maximized></application></applications>|' \
      -e 's|</keyboard>|<keybind key="W-q"><action name="Close"/></keybind></keyboard>|' \
      -e 's|<size>[0-9]*</size>|<size>12</size>|g' /etc/xdg/openbox/rc.xml > "$d/openbox.xml"
  openbox --config-file "$d/openbox.xml" & w=$!
  xsetroot -solid '#0d1021'
  tint2 -c "$share/phone/tint2rc" >/dev/null 2>&1 & t=$!
  sh "$share/phone/term.sh" &                  # a maximized terminal: follows every screen size by itself
  f=
else
  openbox & w=$!
  pcmanfm --desktop >/dev/null 2>&1 & f=$!
  tint2 >/dev/null 2>&1 & t=$!
fi
wait $x
kill $w $f $t 2>/dev/null
rm -rf "$d"
