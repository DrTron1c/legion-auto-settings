# Legion Auto Settings

A [Decky Loader](https://decky.xyz) plugin that sets a Steam game up for your Lenovo Legion Go at the press of a button.
Works out which model you have (Legion Go, Legion Go S, Legion Go 2) and which chip.

**Every game runs as normal until you say otherwise.** Open the plugin, look at what it suggests for the game, and press
**Adjust my settings**. Only then does it change anything, and only for that game. You can undo it any time.

It has not been tested on a real Legion Go yet: so far only against a simulated Steam. Try it on one game first, and please
[open an issue](../../issues) if something is off.

## Presets

- **Recommended**: picks 30 or 60 FPS for each game. 60 where the chip has room for it, a steady 30 where it doesn't.
- **30 FPS**: higher graphics, sharper picture, longer battery.
- **60 FPS**: lower graphics and resolution in demanding games.

Choose one for all games, and a different one for any single game. A game's own preset counts everywhere.

**Balance** fine-tunes a single game at the same FPS: Smoother for less to draw, Sharper for more. The panel says so when a
game is already as smooth or as sharp as it gets.

## The panel

The game you're playing comes first, with its settings, the reason for them and its frame rate right now. Tap its name to pick
another one: recently played games are on top, and there's a search. **See changes and undo** lists every setting that was
changed, old and new. The rest is under **More options**.

Two shortcuts, both off until you use them: **Set up all games** does every installed game at once, and **Automatic setup**
does the same for games you install later too.

## Battery, charger and TV

- **When charging** can have its own preset, for example 30 FPS on battery and 60 when plugged in. Power goes to the maximum.
- **On a TV or monitor** can have its own too, and always gets a resolution made for a big screen (up to 1920x1080).

FPS and power switch while you play. Graphics and resolution follow at the next start. If you change something yourself, in
the game's menu or with Steam's sliders, that change comes back whenever the same preset does.

## FPS check

While you play, the plugin measures the game's real frame rate, from a minute and a half after the start. After about five
minutes if it's clear, or fifteen if it's close:

- a **Recommended** game that misses 60 too often goes to 30
- one that holds 30 with the graphics chip at most half busy tries 60, once
- one that misses 30 gets lighter settings: a lower resolution and lower graphics

Changes wait for the next start. Battery, charger and TV are judged separately. With **30 FPS** or **60 FPS** picked by hand,
it only tells you what it found. Then it stops measuring that game, until you press **Start over** or move Balance.
Needs SteamOS 3.8 or newer. On an older one everything else still works.

## What it sets, for the games you choose

| | Where | When |
|---|---|---|
| In-game graphics | the game's own settings file | while the game is closed |
| Frame limit | Steam's per-game profile | while the game runs |
| Power limit (TDP) | Steam's per-game profile | while the game runs |
| Game resolution | the game's Properties in Steam | from the next launch |

Each can be switched off. A game is set up once per preset. After that your own changes stay, until you pick another
preset or press **Start over**. **Undo: run as normal again** restores what was there before.

In-game graphics are covered for:

- Unreal Engine 4 and 5 games that use the engine's standard `GameUserSettings.ini`
- ELDEN RING, Cyberpunk 2077, Red Dead Redemption 2, The Witcher 3, Baldur's Gate 3 (Linux version), Hogwarts Legacy,
  GTA V Legacy, Fallout 4, Skyrim Special Edition, Lies of P, Crysis 3 Remastered
- Sekiro, DARK SOULS III, ARMORED CORE VI and ELDEN RING NIGHTREIGN, which share ELDEN RING's kind of settings file. Only
  Sekiro's was checked against a real one; a file that turns out different is left alone.

Every other Steam game gets the frame limit, power limit and resolution. A new game has to be started and closed once
before its graphics can be set, because that's when it creates its settings file.

## Where the recommendations come from

1. What the FPS check found on your own device.
2. Reports from owners of the same model on [Deck Verified](https://deckverified.games), when there are any. Reports that
   use frame generation are left out. Launch options in reports are never applied: they can run any command.
3. Otherwise a table in the plugin: how demanding the game is (a list for well-known games, else judged by engine and size),
   and what each chip can hold. These are estimates.

## Install

1. In Decky's settings, turn on **Developer mode**.
2. Download `legion-auto-settings.zip` from the [latest release](../../releases/latest). Leave it zipped.
3. In Decky, under **Developer**, choose **Install Plugin from ZIP File** and pick it.

Needs SteamOS (or another Linux with Steam's Game Mode) and an up-to-date Decky Loader.

## Updates

From version 0.5.0 on, the plugin keeps itself up to date. Every few hours it asks GitHub for a newer release, downloads it,
checks it, and brings up Decky's update window when you're not playing. Press the button there and it's done. Decky asks this
before it replaces any plugin, and that question is left to you. If you turn a version down, it isn't brought up again, but
the button for it stays at the top of the panel.

- **Check for updates**, at the bottom of the panel, looks right away.
- **Go back to version …** returns to the version you had before. It works offline, from a copy the plugin keeps.
- **Update automatically**, under More options, switches the automatic part off.

A download has to match the checksum GitHub lists for it, be complete, and be this plugin. An update that asks for root access
is refused. Your settings and the originals for undoing are kept, both ways.

## Good to know

- Non-Steam games aren't handled.
- If SimpleDeckyTDP, PowerControl, LeGoTDP or Legion Go 2 Companion is installed, the power limit is left to it.
- A few games sync their settings file through Steam Cloud, so a change here can reach your PC.
- Steam doesn't document the settings used here. Each is read back after writing; if a Steam update breaks one, it is left alone.
- Privacy: with **Use Legion Go reports** on, the Steam app ID of a game is sent to deckverified.games when you set it up.
  Looking for updates asks api.github.com for the latest release of this repository, and sends nothing about you or your games.

## Build and test

```bash
pnpm install
pnpm run typecheck
pnpm run build
python3 -m pytest tests          # settings files, decisions, sensors (pip install pytest pywayland)
node --test tests/plugin.test.mjs # the built plugin against a pretend Steam
scripts/package.sh               # out/legion-auto-settings.zip
```

## License

GPL-3.0-only. Includes parts of Loadout (BSD-3-Clause): see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
