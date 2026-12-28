import { definePlugin, useQuickAccessVisible } from "@decky/api";
import {
  ButtonItem,
  ConfirmModal,
  DialogButton,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  showModal,
  SliderField,
  staticClasses,
  TextField,
  ToggleField,
} from "@decky/ui";
import { useEffect, useMemo, useState } from "react";
import { FaSlidersH } from "react-icons/fa";
import {
  balance,
  change,
  choose,
  details,
  getStatus,
  keepLeftover,
  peek,
  refresh,
  setUp,
  setUpAll,
  start,
  subscribe,
  summary,
  turnOn,
  undo,
  undoAll,
  type Change,
  type Choice,
  type GameView,
  type Overview,
  type Part,
  type Preset,
  type Situation,
} from "./auto";
import { lastPlayed, runningApp } from "./steam";
import { checkForUpdate, installUpdate, loadUpdateInfo, startUpdates, useUpdate } from "./update";

const PRESETS: { data: Preset; label: string }[] = [
  { data: "recommended", label: "Recommended" },
  { data: "30", label: "30 FPS" },
  { data: "60", label: "60 FPS" },
];
const PRESET_HELP: Record<Preset, string> = {
  recommended: "60 where your Legion Go has room for it, a steady 30 where it doesn't.",
  "30": "Higher graphics, sharper picture, longer battery.",
  "60": "Smoother. Lower graphics and resolution in demanding games.",
};
const BALANCE_HELP: Record<string, string> = {
  "-1": "Lower graphics or resolution at the same FPS.",
  "0": "",
  "1": "Higher graphics at the same FPS, if the game has room.",
};
const NOW: Record<Situation, string> = { battery: "On battery", charger: "Charging", tv: "On a TV" };
const PARTS: { id: Part; label: string; help: string }[] = [
  { id: "graphics", label: "In-game graphics", help: "Edits the game's settings file while it's closed." },
  { id: "resolution", label: "Game resolution", help: "Used from the next start." },
  { id: "fps", label: "Frame limit", help: "In Steam's per-game profile." },
  { id: "tdp", label: "Power limit (TDP)", help: "In Steam's per-game profile." },
];

const small = { fontSize: "12px", lineHeight: "16px", opacity: 0.8, whiteSpace: "pre-wrap" as const };
const Note = ({ children }: { children: React.ReactNode }) => (
  <PanelSectionRow>
    <div style={{ ...small, padding: "4px 0" }}>{children}</div>
  </PanelSectionRow>
);

function useStatus() {
  const [s, setS] = useState(getStatus());
  useEffect(() => subscribe(setS), []);
  return s;
}

/** Steam's settings say what a game gets, this says where it stands. */
function state(g: GameView): string {
  if (!g.active) return "As normal";
  if (g.graphics === "missing") return "Start it once";
  if (g.graphics === "unrecognised") return "Graphics left alone";
  return summary(g);
}

/** What you're playing first, then what you played last. */
function byRecent(games: GameView[]): GameView[] {
  const running = runningApp();
  const rank = new Map(games.map((g) => [g.appid, g.appid === running ? Infinity : lastPlayed(g.appid)]));
  return [...games].sort((a, b) => rank.get(b.appid)! - rank.get(a.appid)! || a.name.localeCompare(b.name));
}

const MOST = 60;
function GamesModal({ onPick, closeModal }: { onPick(id: number): void; closeModal?(): void }) {
  const { data } = useStatus();
  const [find, setFind] = useState("");
  const games = useMemo(() => byRecent(data?.games ?? []), [data]);
  const hits = games.filter((g) => g.name.toLowerCase().includes(find.trim().toLowerCase()));
  return (
    <ConfirmModal strTitle="Pick a game" bAlertDialog strOKButtonText="Close" closeModal={closeModal}>
      {games.length > 12 && <TextField label="Search" value={find} onChange={(e) => setFind(e.target.value)} />}
      {hits.slice(0, MOST).map((g) => (
        <DialogButton
          key={g.appid}
          style={{ textAlign: "left", marginTop: "6px", height: "auto", padding: "8px 14px" }}
          onClick={() => {
            onPick(g.appid);
            closeModal?.();
          }}
        >
          <div>{g.name}</div>
          <div style={small}>{state(g)}</div>
        </DialogButton>
      ))}
      <div style={{ ...small, marginTop: "8px" }}>
        {!hits.length ? "No game found." : hits.length > MOST ? `${hits.length - MOST} more. Search to find them.` : ""}
      </div>
    </ConfirmModal>
  );
}

function DetailsModal({ game, closeModal }: { game: GameView; closeModal?(): void }) {
  const [list, setList] = useState<Change[] | null>(null);
  useEffect(() => void details(game.appid).then(setList, () => setList([])), []);
  const act = (work: () => unknown) => () => {
    void work();
    closeModal?.();
  };
  return (
    <ConfirmModal strTitle={game.name} bAlertDialog strOKButtonText="Close" closeModal={closeModal}>
      <DialogButton style={{ marginBottom: "6px" }} disabled={!game.undoable} onClick={act(() => undo(game.appid))}>
        Undo: run as normal again
      </DialogButton>
      <DialogButton onClick={act(() => setUp(game.appid))}>Start over</DialogButton>
      <div style={{ ...small, margin: "6px 0 12px" }}>
        Start over replaces changes you made in the game's menu and measures its FPS again.
      </div>
      {list === null && <div style={small}>Loading…</div>}
      {list?.length === 0 && <div style={small}>Nothing in the game's own settings was changed.</div>}
      {list?.map((c, i) => (
        // Focusable, so the list scrolls with the controller.
        <Field key={i} label={c.what} padding="compact" focusable highlightOnFocus>
          <span style={small}>{`${c.old} → ${c.new}`}</span>
        </Field>
      ))}
    </ConfirmModal>
  );
}

/** The frame rate right now, while the panel is open over a running game. */
function Live({ appid }: { appid: number }) {
  const visible = useQuickAccessVisible();
  const [text, setText] = useState("Measuring…");
  useEffect(() => {
    if (!visible) return;
    let on = true;
    const loop = async () => {
      let missed = 0;
      while (on) {
        const r = await peek(appid).catch(() => null);
        if (!on) return;
        missed = r?.fps ? 0 : missed + 1;
        if (r?.fps)
          setText(`${Math.round(r.fps)} FPS${r.load === null ? "" : `, graphics chip ${Math.round(r.load * 100)}% busy`}`);
        else if (missed > 3) setText("Can't be read right now.");
        await new Promise((next) => setTimeout(next, 1000));
      }
    };
    void loop();
    return () => void (on = false);
  }, [appid, visible]);
  return <Field label="Right now" description={text} focusable />;
}

function GameSection({ data, busy }: { data: Overview; busy: boolean }) {
  const [picked, setPicked] = useState(0);
  const running = runningApp();
  const games = useMemo(() => byRecent(data.games), [data.games, running]);
  const game = games.find((g) => g.appid === picked) ?? games[0];
  if (!game) return <PanelSection title="Game"><Note>No installed Steam games found.</Note></PanelSection>;
  const playing = game.appid === running;
  return (
    <PanelSection title={playing ? "Playing now" : "Game"}>
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={() => showModal(<GamesModal onPick={setPicked} />)}>
          {`${game.name}  ▾`}
        </ButtonItem>
      </PanelSectionRow>
      {!game.active && (
        <PanelSectionRow>
          <Field label="Runs as normal" description="The plugin changes nothing here." focusable />
        </PanelSectionRow>
      )}
      {game.rec && (
        <PanelSectionRow>
          <Field
            label={game.active ? `${NOW[data.now]}: ${summary(game)}` : `Suggested: ${summary(game)}`}
            description={game.rec.why}
            focusable
          />
        </PanelSectionRow>
      )}
      {playing && (
        <PanelSectionRow>
          <Live appid={game.appid} />
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <DropdownItem
          label="Preset"
          layout="below"
          disabled={busy}
          rgOptions={[
            { data: "", label: "Same as all games" },
            ...PRESETS,
            ...(data.settings.auto ? [{ data: "off", label: "Off: runs as normal" }] : []),
          ]}
          selectedOption={game.own}
          onChange={(o: { data: Choice | "" }) => void choose(game.appid, o.data)}
        />
      </PanelSectionRow>
      {game.rec && (
        <PanelSectionRow>
          <SliderField
            label="Balance"
            description={game.balance_note || BALANCE_HELP[game.balance]}
            layout="below"
            disabled={busy}
            value={game.balance}
            min={-1}
            max={1}
            step={1}
            notchCount={3}
            notchTicksVisible
            notchLabels={[
              { notchIndex: 0, label: "Smoother", value: -1 },
              { notchIndex: 1, label: "Normal", value: 0 },
              { notchIndex: 2, label: "Sharper", value: 1 },
            ]}
            onChange={(v) => v !== game.balance && void balance(game.appid, v)}
          />
        </PanelSectionRow>
      )}
      {!game.active && (
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy}
            description="Sets this game up, from now on. You can undo it any time."
            onClick={() => void turnOn(game.appid)}
          >
            Adjust my settings
          </ButtonItem>
        </PanelSectionRow>
      )}
      {game.active && game.rec && <Note>{[game.graphics_note, game.measured, game.note].filter(Boolean).join("\n")}</Note>}
      {game.active && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => showModal(<DetailsModal game={game} />)}>
            See changes and undo
          </ButtonItem>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}

function overall(data: Overview): string {
  const on = data.games.filter((g) => g.active);
  if (!on.length) return "Every game runs as normal.";
  const first = on.filter((g) => g.graphics === "missing").length;
  const done = on.filter((g) => ["done", "none", "off"].includes(g.graphics)).length;
  return [
    `${done} of ${data.games.length} games set up, the rest run as normal.`,
    first ? `${first} ${first === 1 ? "needs" : "need"} a first start before the graphics can be set.` : "",
  ].filter(Boolean).join(" ");
}

function Options({ data, busy }: { data: Overview; busy: boolean }) {
  const s = data.settings;
  const conflict = data.power_conflict;
  return (
    <>
      {PARTS.map((p) => (
        <PanelSectionRow key={p.id}>
          <ToggleField
            label={p.label}
            description={p.id === "tdp" && conflict ? `Left to ${conflict}, which sets it already.` : p.help}
            disabled={busy || (p.id === "tdp" && !!conflict)}
            checked={s.use[p.id] && !(p.id === "tdp" && !!conflict)}
            onChange={(on) => void change({ [p.id]: on })}
          />
        </PanelSectionRow>
      ))}
      <PanelSectionRow>
        <ToggleField
          label="FPS check"
          description="Measures games while you play and moves Recommended ones to 30 or 60 if that fits better."
          checked={s.check}
          onChange={(check) => void change({ check })}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <ToggleField
          label="Use Legion Go reports"
          description="Looks a game up on deckverified.games when you set it up. The site receives its Steam app ID."
          checked={s.reports}
          onChange={(reports) => void change({ reports })}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <ToggleField
          label="Update automatically"
          description="Looks for a new version every few hours, and brings up Decky's update window when you're not playing."
          checked={s.updates}
          onChange={(updates) => void change({ updates })}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <ToggleField label="Notifications" checked={s.notify} onChange={(notify) => void change({ notify })} />
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem
          layout="below"
          disabled={busy || !data.games.some((g) => g.undoable)}
          onClick={() =>
            showModal(
              <ConfirmModal
                strTitle="Put every game back?"
                strDescription="Every game runs as normal again, with its settings from before this plugin."
                strOKButtonText="Put back"
                onOK={() => void undoAll()}
              />,
            )
          }
        >
          Put all originals back
        </ButtonItem>
      </PanelSectionRow>
      <Note>{[data.device?.name, data.device?.chip].filter(Boolean).join(" · ")}</Note>
    </>
  );
}

function UpdateReady() {
  const { info, busy, installing } = useUpdate();
  if (!info?.newer) return null;
  return (
    <PanelSection title="Update">
      <PanelSectionRow>
        <ButtonItem
          layout="below"
          disabled={!!busy}
          description={installing || `You have ${info.current}. Your settings are kept.`}
          onClick={() => void installUpdate()}
        >
          {busy === "downloading" ? "Downloading…" : `Update to ${info.latest}`}
        </ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}

function Updates({ version }: { version: string }) {
  const { info, busy, checked, back } = useUpdate();
  useEffect(() => void loadUpdateInfo(), []);
  const previous = info?.previous;
  return (
    <PanelSection title={`Version ${version}`}>
      <PanelSectionRow>
        <ButtonItem layout="below" disabled={!!busy} onClick={() => void checkForUpdate()}>
          {busy === "checking" ? "Checking…" : "Check for updates"}
        </ButtonItem>
      </PanelSectionRow>
      {checked && <Note>{checked}</Note>}
      <PanelSectionRow>
        <ButtonItem
          layout="below"
          disabled={!!busy || !previous}
          description={
            back ||
            (previous
              ? `The version you had before. ${version} won't come back unless you press Update.`
              : "Works once you've updated. The plugin keeps this version for you to return to.")
          }
          onClick={() => void installUpdate({ back: true })}
        >
          {previous ? `Go back to version ${previous}` : "Go back to the previous version"}
        </ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}

function Content() {
  const { data, busy, message } = useStatus();
  const [more, setMore] = useState(false);
  useEffect(() => void refresh().catch(() => undefined), []);
  if (!data) return <Note>Loading…</Note>;
  if (!data.device)
    return (
      <>
        <Note>This plugin only runs on a Lenovo Legion Go, Legion Go S or Legion Go 2. Nothing was changed.</Note>
        <UpdateReady />
        <Updates version={data.version} />
      </>
    );
  const s = data.settings;
  return (
    <>
      <UpdateReady />
      {(busy || message) && (
        <PanelSection>
          <Note>{busy || message}</Note>
        </PanelSection>
      )}
      {data.leftover > 0 && (
        <PanelSection title="From the last version">
          <Note>
            {`${data.leftover} ${data.leftover === 1 ? "game was" : "games were"} set up automatically by an earlier version. Games now run as normal unless you choose otherwise.`}
          </Note>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={!!busy} onClick={() => void undoAll(true)}>
              Put them back to normal
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={!!busy} onClick={() => void keepLeftover()}>
              Keep them set up
            </ButtonItem>
          </PanelSectionRow>
        </PanelSection>
      )}
      <GameSection data={data} busy={!!busy} />
      <PanelSection title="All games">
        <PanelSectionRow>
          <ToggleField
            label="Automatic setup"
            description="Sets up every game by itself, and new ones as you install them."
            checked={s.auto}
            onChange={(auto) => void change({ auto })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="Preset"
            description={PRESET_HELP[s.preset]}
            layout="below"
            disabled={!!busy}
            rgOptions={PRESETS}
            selectedOption={s.preset}
            onChange={(o: { data: Preset }) => void change({ preset: o.data })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="When charging"
            layout="below"
            disabled={!!busy}
            rgOptions={[{ data: "same", label: "Same preset, full power" }, ...PRESETS]}
            selectedOption={s.charger}
            onChange={(o: { data: Preset | "same" }) => void change({ charger: o.data })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="On a TV or monitor"
            layout="below"
            disabled={!!busy}
            rgOptions={[{ data: "same", label: "Same as when charging" }, ...PRESETS]}
            selectedOption={s.tv}
            onChange={(o: { data: Preset | "same" }) => void change({ tv: o.data })}
          />
        </PanelSectionRow>
        {!s.auto && data.games.some((g) => !g.active) && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={!!busy}
              onClick={() =>
                showModal(
                  <ConfirmModal
                    strTitle={`Set up all ${data.games.length} games?`}
                    strDescription="Uses the preset above for each game that has none of its own. You can put them all back under More options."
                    strOKButtonText="Set up all"
                    onOK={() => void setUpAll()}
                  />,
                )
              }
            >
              Set up all games
            </ButtonItem>
          </PanelSectionRow>
        )}
        <Note>{overall(data)}</Note>
      </PanelSection>
      <PanelSection>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => setMore(!more)}>
            {more ? "Fewer options" : "More options"}
          </ButtonItem>
        </PanelSectionRow>
        {more && <Options data={data} busy={!!busy} />}
      </PanelSection>
      <Updates version={data.version} />
    </>
  );
}

export default definePlugin(() => {
  const stops = [start(), startUpdates()];
  return {
    name: "Legion Auto Settings",
    titleView: <div className={staticClasses.Title}>Legion Auto Settings</div>,
    content: <Content />,
    icon: <FaSlidersH />,
    onDismount: () => stops.forEach((stop) => stop()),
  };
});
