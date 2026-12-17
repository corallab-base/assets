# Kitchen

Kitchen with a counter, sink, dishwasher and cabinets. Ten doors and one drawer move.

```python
from corallab_assets import get_resource_path
urdf = str(get_resource_path("kitchen/kitchen.urdf"))
```

## Frame

Metres. `x` points left when facing the kitchen, `y` points out from the rear wall, `z` is up from the floor.
The countertop is at `z = 0.91`. "Left" and "right" in names are as seen when facing the kitchen.

## Joints

Every joint is 0 when closed and positive when open. The ranges below are the defaults.

| Joint | Range |
|---|---|
| `lower_left_door_joint`, `lower_right_door_joint` | 0 to 90° |
| `sink_left_door_joint`, `sink_right_door_joint` | 0 to 90° |
| `upper_right_unit_left_door_joint` | 0 to 102° |
| `upper_right_unit_right_door_joint` | 0 to 90° |
| `center_upper_left_door_joint`, `center_upper_right_door_joint` | 0 to 90° |
| `left_upper_left_door_joint`, `left_upper_right_door_joint` | 0 to 90° |
| `drawer_joint` | 0 to 0.40 m |

Limits in the URDF are in radians. For a static kitchen, hold the joints at fixed values.

## Changing the measurements

Edit `kitchen_measurements.yaml`, then run this from the repo root (needs `numpy` and `pyyaml`):

```
python corallab_assets/kitchen/generate.py
```

This overwrites `kitchen.urdf`, `collision_boxes.json` and `meshes/visual/`, so don't edit those by hand.
Add `--out some/folder` to write a copy elsewhere instead.
Dimensions that contradict each other stop with an error and change nothing.

The widths of the lower cabinets, sink base and dishwasher are fixed by the base shape and can't be set in the file.

## Files

- `kitchen.urdf`: visual meshes, box collisions. The floor and walls are in a separate `room` link, so they are easy to remove.
- `meshes/visual/*.obj`: one mesh per part, in the frame of its link.
- `collision_boxes.json`: the URDF's collision boxes, grouped by link and given in the link frame.
- `kitchen_measurements.yaml`: the dimensions, hinges, joint limits and masses. Edit this one.
- `generate.py`: rebuilds the URDF, meshes and collision boxes.
- `source/`: the base kitchen shape that `generate.py` resizes.

## Limitations

- The main dimensions were measured. Other depths and panel thicknesses, hinge positions, joint limits, masses, damping and friction are assumed.
- The centre and left upper cabinets, the dishwasher and the drawer box are solid. Their doors open onto a solid face, and nothing fits in the drawer.
- The dishwasher does not open.
- Neighbouring doors hit each other if both are opened fully: `lower_left`/`sink_right`, `upper_right_unit_left`/`center_upper_right` and `center_upper_left`/`left_upper_right`.
- The faucet's collision shape is one box around the whole curve.
