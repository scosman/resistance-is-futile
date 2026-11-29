#!/usr/bin/env bash
# Run in the stereo container: ir-ctl (v4l-utils) for manual debugging. irtx itself needs nothing.
set -euo pipefail
apt-get update
apt-get install -y v4l-utils
