import { useEffect, useState } from "react";
import { api, type Device } from "./api";
import Icon from "./Icon";

// The API returns naive UTC timestamps (SQLite); mark them as UTC before parsing.
function parseUtc(value: string | null): Date | null {
  if (!value) return null;
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : value + "Z");
}

function lastSeen(value: string | null): { label: string; online: boolean } {
  const d = parseUtc(value);
  if (!d) return { label: "Never connected", online: false };
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  if (mins < 3) return { label: "Online", online: true };
  if (mins < 60) return { label: `Last seen ${mins} min ago`, online: false };
  const hours = Math.round(mins / 60);
  if (hours < 48) return { label: `Last seen ${hours} h ago`, online: false };
  return { label: `Last seen ${d.toLocaleDateString()}`, online: false };
}

export default function DevicesSettings() {
  const [devices, setDevices] = useState<Device[]>([]);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      setDevices(await api.listDevices());
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  }

  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, []);

  async function claim(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setStatus(null);
    if (!code.trim()) return;
    setBusy(true);
    try {
      const d = await api.claimDevice(code.trim(), name.trim() || undefined);
      setStatus(`Paired “${d.name}”. It will update within a few seconds.`);
      setCode("");
      setName("");
      await load();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    } finally {
      setBusy(false);
    }
  }

  async function rename(d: Device) {
    const next = prompt("Rename display", d.name);
    if (!next || !next.trim() || next.trim() === d.name) return;
    try {
      await api.renameDevice(d.id, next.trim());
      await load();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  }

  async function remove(d: Device) {
    if (!confirm(`Unpair “${d.name}”? It will show a new pairing code.`)) return;
    try {
      await api.removeDevice(d.id);
      await load();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  }

  return (
    <div className="space-y-6 max-w-xl">
      <form
        onSubmit={claim}
        className="rounded-3xl bg-surface border border-line shadow-sm p-5 space-y-4"
      >
        <p className="text-sm text-ink-2">
          Turn on the display. Once it's on Wi-Fi it shows a 6-character code. Enter it here.
        </p>
        <div className="grid sm:grid-cols-2 gap-3">
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted font-semibold uppercase tracking-wider">Pairing code</span>
            <input
              value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              placeholder="K7P-4QX"
              autoCapitalize="characters"
              autoComplete="off"
              spellCheck={false}
              maxLength={12}
              className="px-3 py-2.5 rounded-xl bg-bg-2 border border-line text-lg tracking-widest font-mono"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted font-semibold uppercase tracking-wider">Name (optional)</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Kitchen"
              maxLength={60}
              className="px-3 py-2.5 rounded-xl bg-bg-2 border border-line text-base"
            />
          </label>
        </div>
        <button
          type="submit"
          disabled={busy || !code.trim()}
          className="px-4 py-2 rounded-2xl bg-primary text-white font-medium shadow-sm disabled:opacity-50"
        >
          Pair display
        </button>
        {status && <p className="text-success text-sm">{status}</p>}
        {error && <p className="text-danger text-sm">{error}</p>}
      </form>

      <div className="rounded-3xl bg-surface border border-line shadow-sm divide-y divide-line">
        {devices.length === 0 && (
          <p className="p-5 text-sm text-muted">No displays paired yet.</p>
        )}
        {devices.map((d) => {
          const seen = lastSeen(d.last_seen_at);
          return (
            <div key={d.id} className="flex items-center gap-3 p-4">
              <Icon name="monitor" size={22} color="var(--color-ink-2)" />
              <div className="flex-1 min-w-0">
                <div className="font-semibold truncate">{d.name}</div>
                <div className="text-xs text-muted flex items-center gap-1.5">
                  <span
                    className={
                      "inline-block w-2 h-2 rounded-full " +
                      (seen.online ? "bg-success" : "bg-line")
                    }
                  />
                  {seen.label}
                </div>
              </div>
              <button
                onClick={() => rename(d)}
                className="p-2 rounded-xl hover:bg-bg-2"
                aria-label="Rename"
              >
                <Icon name="pencil" size={18} color="var(--color-ink-2)" />
              </button>
              <button
                onClick={() => remove(d)}
                className="p-2 rounded-xl hover:bg-bg-2"
                aria-label="Unpair"
              >
                <Icon name="trash" size={18} color="var(--color-danger)" />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
