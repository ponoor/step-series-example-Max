# step-series-example-Max

Example patches that control [STEP400](https://github.com/ponoor/STEP400) and STEP800 stepper motor drivers from [Cycling '74 Max](https://cycling74.com/) with OSC (Open Sound Control).

![image](https://user-images.githubusercontent.com/1097902/113827924-cd5df780-97be-11eb-9885-775c48d69d10.png)

## Requirements

- Firmware v2.2.0
- Max 8 or later (the patches are saved with Max 9)
- Only standard Max objects. No external objects.

## Files

- `STEP400.maxpat` for STEP400
- `STEP800.maxpat` for STEP800

## Getting started

1. Connect your PC and the board with Ethernet. Set the static IP address of your PC to `10.0.0.10`.
2. Open the patch for your board.
3. Set the board ID and the ID of the patch to the same number.
4. Send `/setDestIp` first. Without it, the board does not send replies.
5. Go through the tabs in order, 1 to 6 on the top level of the patch. The comments in the patch explain each step.

## Documentation

The guides and the OSC command reference are at <https://ponoor.com/docs/step-series/en/>. The "Open Guide" button in a tab opens the page about that tab.

## Older firmware

For firmware v2.1.0 or earlier, use the patch at tag [`0.1`](../../tree/0.1).

## Contributing

To edit the patches, see [dev/README.md](dev/README.md).
