#!/bin/sh
set -eu

state_file=/var/lib/domiinfra-lab-service
action="${1:-status}"

case "$action" in
  status)
    state="$(cat "$state_file")"
    echo "$state"
    [ "$state" = "running" ]
    ;;
  start|restart)
    echo "running" >"$state_file"
    printf '%s INFO application service %s\n' "$(date -Iseconds)" "$action" >>/var/log/domiinfra-lab/application.log
    ;;
  stop)
    echo "stopped" >"$state_file"
    printf '%s WARN application service stopped\n' "$(date -Iseconds)" >>/var/log/domiinfra-lab/application.log
    ;;
  *)
    echo "Usage: domiinfra-lab-service status|start|stop|restart" >&2
    exit 2
    ;;
esac
