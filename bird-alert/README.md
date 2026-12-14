# Bird Alert station

This entry point uses the Avian Visitors collage, bird illustrations, silhouette packing, labels and time picker. Click a bird to play its most recent Nano detection in the selected period. The player offers the latest 100 matching calls, with browser-local timestamps and peak BirdNET scores. Each species is an unreviewed model suggestion. A score is not a calibrated probability that the species is present.

The Python service reads the worker’s SQLite database in read-only mode. It selects the active analysis profile and completed, timestamped Nano uploads. When a listener requests a call, the worker exports just that detection as a PCM WAV with its usual constant playback gain. The temporary WAV is discarded after the response. The browser can request byte ranges for seeking.

## Run on the homeserver

Use the Bird Alert worker environment and a checkout of this branch in `~/bird-alert/collage`. The service expects `birdnet_worker.py` in `~/bird-alert/worker` and recordings and databases in `~/bird-alert/data`. No Pi installer is needed.

```sh
cd ~/bird-alert/collage
systemctl --user link "$PWD/bird-alert/bird-collage.service"
systemctl --user daemon-reload
systemctl --user enable --now bird-collage
```

The server listens on loopback. On your viewing computer, forward its port using your SSH alias and open [the live collage](http://127.0.0.1:8772/).

```sh
ssh -NT -L 127.0.0.1:8772:127.0.0.1:8772 homeserver
```

## Regional illustrations

Run the coverage check on the homeserver. The output reports whether each scientific name in the detection history has matching artwork.

```sh
~/bird-alert/worker/.venv/bin/python bird-alert/serve.py --art-status
```

The included set contains 333 species. Species without illustrations still have playable calls under **Recordings**. To use a complete regional set, supply `--art /path/to/set` to the server and coverage check. That directory must contain its matching `illustrations/*.png`, `dims.json`, and `masks.json`. A replacement set should cover the existing birds as well as the new ones. Check the artist’s credits and license when adding a set. [Avian Visitors regional bundles](https://github.com/Twarner491/AvianVisitors/blob/avian-visitors/illustration-bundles.md)
