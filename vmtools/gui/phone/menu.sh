# The phone home menu: one thumb-sized row per action.
s=/usr/local/share/rconsole-gui/phone
pick=$(printf '%s\n' Terminal Files "Text editor" "Open windows" "All apps" "Close window" |
       rofi -dmenu -i -no-custom -theme "$s/menu.rasi")
case $pick in
  Terminal) sh "$s/term.sh" & ;;
  Files) TITLE=Files sh "$s/term.sh" nnn -e /root & ;;
  "Text editor") TITLE=Editor sh "$s/term.sh" nano & ;;
  "Open windows") exec rofi -show window -theme "$s/menu.rasi" ;;
  "All apps") exec rofi -show drun -theme "$s/menu.rasi" ;;
  "Close window") sleep 0.2; xdotool key super+q ;;
esac
