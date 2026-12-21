#!/bin/sh
# Servo tuning, axis Z
cd "$(dirname "$0")" && exec linuxcnc tune-z.ini "$@"
