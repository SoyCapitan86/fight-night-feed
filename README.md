# Fight Night feed

UK televised boxing listings as one JSON file, [`feed.json`](feed.json), for a personal Android app.

- `data/events.json` is edited: shows, UK channels, bouts, times and results, each with its sources.
- `data/fighters.json` maps each fighter to a Wikipedia page, with typed-in facts where there isn't one.
- `data/faces.json` says where the face is in a photo, so the app can crop to it. It is keyed by the photo's file name on
  Wikimedia Commons: `x` and `y` are the middle of the head and `size` its height, chin to crown, as fractions of the photo.
- `tools/build.py` adds records and photos from Wikipedia, estimates ring walks, checks everything and writes `feed.json`.

Times are UK time in `data/` and UTC in `feed.json`. Ring walks are estimates unless marked `listed`.

Fighter records and biographical details come from Wikipedia contributors under CC BY-SA 4.0, linked from each fighter's
`wiki` field. Photos are linked from Wikimedia Commons, with the author and licence in each `photo`.
