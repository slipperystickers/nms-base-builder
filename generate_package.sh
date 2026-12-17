#!/bin/sh
set -e
/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python-exit-code 1 --python tools/check_walk_bundle.py --
/Applications/Blender.app/Contents/MacOS/Blender  --command extension build --source-dir "./src/addons/no_mans_sky_base_builder"
