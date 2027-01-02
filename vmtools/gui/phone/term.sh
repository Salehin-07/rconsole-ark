# One look for every phone terminal window. Arguments (if any) are the command to run in it.
title=${TITLE:-Terminal}
[ $# -gt 0 ] && set -- -e "$@"
exec xterm -T "$title" -fa 'DejaVu Sans Mono' -fs 11 -bg '#0d1021' -fg '#e4e7fb' -cr '#2dd4bf' "$@"
