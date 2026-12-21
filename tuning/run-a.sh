#!/bin/sh
# Servo tuning, axis A
cd "$(dirname "$0")" && exec linuxcnc tune-a.ini "$@"
