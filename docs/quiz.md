# Music quiz

The quiz builds on Hitster-safe mode. Every ordinary screen keeps hiding the
music, while a page for the players shows the clues the host reveals: year,
artist, title and cover, in that order.

## Getting started

1. Set `quiz_password` under `outputs`, `config` in `config.yaml` (also found as
   the raw config under **Advanced** in the config UI), and restart. Without it
   the quiz is off.
2. Open the players' page on a TV or tablet: the config UI's address followed by
   `/quiz`, for example `http://192.168.1.10:8090/config/quiz`.
3. Open **Dashboard > Quiz** on your phone, enter the password, choose where the
   music comes from and press **Start quiz**. This turns on Hitster-safe mode.
4. Play a song. Enter its year if you like, and reveal the clues one by one. The
   next song starts a new, hidden round by itself.
5. Press **End quiz** when you are done. Hitster-safe mode stays on until you
   turn it off yourself, which brings back the ordinary music display.

Good to know:

- Most music players don't report a year. Without one, "Unknown" is shown. A year
  from the player may be that of a later release.
- A pause, or lost contact with the player, hides the clues. The song then counts
  as a new round. How fast that happens depends on `poll_interval_seconds`.
- Hitster-safe mode can't be turned off while a quiz is running, not from Home
  Assistant either.
- A reload of the config starts the round over, hidden. A restart ends the quiz
  and, as before, Hitster-safe mode with it.

## Only for people you trust

The password stops the players from revealing clues by accident or for fun. It
isn't protection against someone who really wants to know: anyone who can open
the config UI can also read the config, test a source or restart the app, and
anyone with access to the MQTT broker can control the app. Use the quiz on a home
network you trust, with a players' screen you control, and don't expose it to the
internet. Use a password you don't use for anything else.

## API

Below the config UI's address. Host requests need the header `X-Quiz-Password`
(URL-encoded); changes also need `X-Requested-With: XMLHttpRequest`. They answer
with the quiz's state, 401 for a wrong password, 503 if the quiz is off, 400 for a
value that can't be used and 409 if the round or step has changed, in which case
nothing happens.

| Request | Body |
|---|---|
| `GET /api/quiz/host` | |
| `POST /api/quiz/start` | `source` |
| `POST /api/quiz/year` | `round_id`, `year` (four digits, or empty) |
| `POST /api/quiz/next` | `round_id`, `step` (the one showing now) |
| `POST /api/quiz/hide` | |
| `POST /api/quiz/stop` | |

`GET /api/quiz/display` is for the players. It returns `active`, `round`,
`round_id` and `step` (0-4), plus `year`, `artist`, `title` and `cover` once each
has been revealed. `GET /api/quiz/cover/<round_id>` returns the cover in step 4,
else 404. Nothing is cacheable.
