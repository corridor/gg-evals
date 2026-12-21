# gg-eval desktop app

An Electron window over the command line in `../engine`. It runs `gg-eval` commands with `--json` and shows what they return. It doesn't talk to a model or to the network itself.

## Run it in development

You need Node 22 (see `.nvmrc`) and [uv](https://docs.astral.sh/uv/).

```sh
cd app
npm install
npm start
```

By default the app runs the engine in this repository with `uv run --project ../engine gg-eval`.

## Point it at another engine

In development, set `GG_EVAL_ENGINE` to the command to run instead. A packaged app ignores it. It's split on spaces, with quotes for parts that have spaces, and run without a shell. Use full paths: the engine doesn't run in the folder you start the app from.

To try the app without the real engine, use the fake one the tests use:

```sh
GG_EVAL_ENGINE="node $PWD/test/fake-engine.mjs" FAKE_ENGINE_DELAY_MS=3000 FAKE_ENGINE_TASK_MS=800 npm start
```

`test/fake-engine.mjs` lists the other settings it reads. Its catalog and results have the real engine's shapes.

The app stops `status`, `catalog`, `find` and `results` if they take more than a minute, and `suggest` after 15 minutes. The first call after launch gets 10 minutes, since uv may be installing the engine. A run has no limit, and Cancel stops it. A repeat of a question still being answered shares that answer, and the app runs at most 8 engines at once.

## gg-login

The app keeps [gg-login](https://github.com/corridor/gg-login) running, so the engine can grade and suggest with the person's own Claude Code or Codex. On launch it asks for gg-login's `/health` at 127.0.0.1, on `GG_LOGIN_PORT` or 5180. If gg-login answers, the app uses that one and leaves it running on quit. If another program answers, the app says so. If nothing does, it starts the copy in `vendor/gg-login` in an Electron utility process, with only the environment it needs, starts it again if it stops (5 times in a row at most, waiting 1, 2, 4, 8 and 16 seconds), and stops it on quit.

That copy is gg-login's own file, unchanged: `vendor/gg-login/README.md` records its tag, commit and SHA-256, a test checks the hash, and `scripts/refresh-gg-login.mjs` replaces it with another tag's. In development, `GG_EVAL_GG_LOGIN` names another script to start instead, such as `test/fake-gg-login.mjs`. A packaged app ignores it.

## Look

Greys and status colours come from Corridor's design tokens, copied into `src/renderer/corridor-tokens.css` from `corridor/gg-skills` (Apache-2.0); its header names the commit. The app's own colours are over them in `src/renderer/styles/theme.css`, and its type is chosen in `src/renderer/fonts.ts` and `fonts.css`. Light and dark follow the system setting unless one is picked in the sidebar.

The app icon is drawn in `assets/icon/icon.svg`, with a bolder `icon-small.svg` for 16 and 32 px. After changing either, run `npm run icons` on macOS to remake `icon.icns`, `icon.ico` and `icon.png` beside them; the builds use those.

## Licenses

The fonts are Bricolage Grotesque and Hanken Grotesk, bundled from `@fontsource-variable/bricolage-grotesque` and `@fontsource-variable/hanken-grotesk` under the SIL Open Font License 1.1, so the page loads nothing from the network. gg-login ships unchanged under its MIT license, which is in `vendor/gg-login/LICENSE` and next to it in the app. A build writes `licenses.md` next to the page with the license of each library and font it bundles.

## Checks

```sh
npm run lint        # Biome
npm run typecheck
npm test
npm run format      # lets Biome fix formatting and what it can of the lint
```

With `GG_EVAL_ENGINE` set, `npm test` also checks a few names against that engine, offline. `test/percent-fixture.json` holds how Python shows percents; `test/make-percent-fixture.py` remakes it.

## Package it

```sh
npm run package   # out/gg-eval-<platform>-<arch>/
npm run make      # a .zip, and a .dmg on macOS, in out/make/
```

The packaged app carries the engine's source and runs it with the `uv` it finds on the computer, keeping the engine's Python environment in the app's data folder. It doesn't include uv or Python, and says where to get uv if it can't find it.

## Release it

Set `version` in `package.json` to the new number and merge that. Then tag the commit and push the tag:

```sh
git tag v0.2.0
git push origin v0.2.0
```

The Release workflow builds the app for macOS (Apple silicon and Intel: a `.dmg` and a `.zip` each), Windows (a Setup `.exe` and a `.zip`) and Linux (a `.deb` and a `.zip`), then makes a draft release with those files and `SHA256SUMS.txt`. It fails if the tag and `version` differ. Wait for it to finish, check the draft under Releases, edit the notes, and press Publish. Running the workflow by hand from the Actions tab does the same builds as a dry run and keeps the files on the run page, with no release.

Builds are unsigned until the repository has signing secrets. With `APPLE_CERTIFICATE` (a base64 Developer ID `.p12`), `APPLE_CERTIFICATE_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD` and `APPLE_TEAM_ID` set, the macOS builds are signed and notarized. Signing switches on only when all five are set; with any missing, the build is unsigned. Windows builds are unsigned.

### Opening an unsigned build on macOS

macOS blocks an app that isn't signed and notarized, and says it can't check it for malware. To open it anyway: try to open the app once, then go to System Settings > Privacy & Security, scroll down to the message about gg-eval, click Open Anyway, and enter your password. You only need to do this the first time. Windows may show a SmartScreen warning for an unsigned build: click More info, then Run anyway.
