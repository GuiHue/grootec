#!/bin/sh
# Servo tuning, axes X and Y
cd "$(dirname "$0")" && exec linuxcnc tune-xy.ini "$@"
