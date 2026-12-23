---
name: media
description: Play music and videos — "включи песню/трек/музыку …", "поставь что-нибудь для учёбы", "включи видео/ролик/клип про …", pause, next, volume of JustDay's own player. Music is found on YouTube, downloaded and played in JustDay's player on the Dynamic Island; videos play in the island, a window or on YouTube (the user is asked where). Use this instead of opening YouTube in the browser for listening/watching.
---

# Music and video (`justday play` / `justday video` / `justday player`)

JustDay has its own player. Don't open YouTube in the browser to *play* something — use these commands.
Each prints JSON (`ok`, `title`, `done`). The island already shows what plays (cover, bars, a player on click).
**After starting music or a video say NOTHING** — no "включено", no "играет …", no artist or title: your final
reply is empty (the done chime is enough). If you picked the wrong thing, the user will say so. Speak only on an
error ("не нашёл …") or when the user asked a question. Never read file paths aloud.

## Music
| Want | Command |
|---|---|
| a song | `justday play "AC/DC Back in Black"` — write the query as it would be on YouTube (artist + title in their original language/spelling: «эйси диси» → `AC/DC`) |
| an album / a playlist / "best of" | `justday play "Linkin Park Meteora" playlist=1` — the whole album in order (official uploads preferred); a YouTube playlist link works too |
| shuffled | add `shuffle=1` («включи вперемешку …», «перемешай») |
| several songs / an artist / a mood | `justday play "Linkin Park" count=8`, `justday play "lofi hip hop for studying" count=10` — the first starts in ~3 s, the rest queue up in the background |
| add to the queue | `… add=1` (after the queue) · `… next=1` (right after the current song) |
| a local file or a folder | `justday play ~/Music/album` |
| a YouTube link | `justday play "https://youtu.be/…"` |
| control | `justday player pause \| resume \| toggle \| next \| prev \| restart \| stop` |
| jump / volume | `justday player seek 90` · `justday player volume 40` (the player's own level, 0–130) |
| the colour on the island | `justday player color жёлтый` · `#ffd23f` · `cover` (take the artwork's colour) · `auto` (ask the model again). The colour of a track is chosen by what the music is about and remembered; change it only when asked |
| repeat | `justday player repeat one` (this song, «на повтор») · `repeat all` (the whole queue) · `repeat off` |
| shuffle | `justday player shuffle on` / `off` |
| a song from the queue | `justday player jump 4` (index from `status` → `queue`) |
| what is playing | `justday player status` |

Songs are saved to ~/Music/JustDay/YouTube and play from disk next time (offline too).
Artist without a song («включи Linkin Park») → their top songs: `count=15`. An album («альбом Meteora») → `playlist=1`.
**His taste comes first.** "Что угодно", "любую", "что мне нравится", "что-нибудь нормальное", "под настроение",
"для учёбы / в дорогу / на тренировку": run `justday taste` FIRST and choose only inside it: his artists, or
artists of the same genre and energy. Never a generic query like "популярная музыка", "хиты 2026", "top songs":
on 21 Dec that played a song about LOL dolls and he was furious. No hint at all → `justday play` of his own
library is better than any guess. A mood → his artists that fit it (`justday play "Sewerslvt" count=8`), not
a YouTube mood mix.
His own playlists: `justday player playlists` lists them, `justday player playlist NAME` plays one,
`justday player playlist_add NAME` puts the current song in it. «Включи плейлист X» means HIS X if it exists.
Sound: `justday player sound slowed|bass|fast|off` («сделай slowed на ночь», «бас для машины»).
System volume ("громче", "тише") is `wpctl`, not the player.
"Потом", "следующим": don't break what is playing, use `next=1` or `add=1`, not a bare `play`.
"Похожее": keep the source track's energy and manner (calm after calm). Unsure: check `justday history`.
"Что играло", "последнюю песню": `justday history`, then `justday play` that line; don't ask for the title.
"Запомни раз и навсегда" for a name or a song ("Temporarily" is this exact song): `justday pin WORD = exact query`, then `justday play WORD` always plays it. Remove: `justday pin --remove WORD`.

## Video
`justday video "what to find or a link"` — finds the video and **asks the user where to play it** (the island shows three buttons: in the island, in a window, on YouTube; the user can also answer by voice). Wait for it; it returns `where`.
If the user already said where («в окне», «на ютубе», «прямо тут», «на весь экран» = window): `where=island|window|browser`.
Local video files: `justday video ~/Videos/clip.mp4 where=window`.
In the island a video downloads first (≤720p, 8 fragments at a time; a few seconds for a clip, ~10 s for a 20-minute video); window and YouTube start at once.
Pause / resume / close a video in the island: `justday player pause|resume|stop`.

Choosing a video: tutorials and lectures → reputable channels, sane length; "клип" = the official music video.

**"Рандомное видео от X" is handled by the daemon itself** — you will usually never see such a request. If one
reaches you anyway, run `justday video "X"` once and let it pick; never write a script that lists a channel and
rolls a die (that costs the user half a minute and shows a wall of code on the island).
