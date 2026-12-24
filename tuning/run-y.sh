#!/bin/sh
# Servo tuning, axis Y
cd "$(dirname "$0")" && exec linuxcnc tune-y.ini "$@"
