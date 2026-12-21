#!/bin/sh
# Servo tuning, axis X
cd "$(dirname "$0")" && exec linuxcnc tune-x.ini "$@"
