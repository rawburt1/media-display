# Display modes

A display mode lets a few screens complement each other while music or a film
plays. Choose the screens and the mode under **Displays > Display mode** in the
config UI. The mode is temporary: it isn't saved, and a restart goes back to
normal. A config reload keeps it.

| Screen | Music | Film (films and episodes) |
|---|---|---|
| `pixoo` (64x64) | Album cover | Poster |
| `pixoo16` | A note and a progress bar | A genre symbol and a progress bar |
| `esp_display` | Artist, title and album | Title and minutes left |
| `web` | Artist photo and lyrics, if known | Backdrop and description, if known |

- Anything other than the mode's own kind of media is shown as usual.
- The chosen screens must have the same content filters (`allow_*` and
  `deny_*`), so that they follow the same playback. `active_hours` may differ.
- Schedules, filters and Hitster-safe mode always win over a display mode.
- Science fiction, romance and horror have their own symbols, in that order;
  other films get a film strip.
- The progress bar and the minutes left follow the position the player last
  reported. Without one, they are left out.
- The ESP32 needs no new firmware: the text is part of the picture it fetches.

## API

Below the config UI's address (for example `/config`):

- `GET /api/display-mode` returns `mode` (`normal`, `music` or `film`),
  `version`, `reason` (why the app itself went back to normal, else empty) and
  `screens`: `type`, `instance_index` (from 0), `name` and `chosen`.
- `POST /api/display-mode` takes `version` (as last read), `mode` and `members`,
  a list of `type` and `instance_index`. It needs the header
  `X-Requested-With: XMLHttpRequest`, like every change in the config UI. It
  answers 400 with an `error` if the choice isn't possible, and 409 if the mode
  was changed since it was read. Nothing is changed in either case.
