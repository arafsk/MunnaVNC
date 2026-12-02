import { useCallback, useEffect, useState } from "react";
import type { CloudUser, Team, TeamDetail } from "../types";
import { cloud } from "../lib/cloud";
import { formatError } from "../lib/api";

export default function Account() {
  /** What the URL field shows (editable). */
  const [serverInput, setServerInput] = useState("");
  /** What the commands actually use (env override applied). */
  const [effectiveUrl, setEffectiveUrl] = useState("");
  /** The relay URL field (editable). */
  const [relayInput, setRelayInput] = useState("");
  /** What the commands actually use (env override applied). */
  const [effectiveRelay, setEffectiveRelay] = useState("");
  const [user, setUser] = useState<CloudUser | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** Set when `/me` failed for a reason other than "no session". */
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);

  const checkSession = useCallback(async () => {
    setSessionError(null);
    try {
      setUser(await cloud.me());
    } catch (e) {
      // Keep `user` untouched: an unreachable server is not a sign-out.
      setSessionError(formatError(e));
    }
  }, []);

  useEffect(() => {
    cloud
      .config()
      .then((c) => {
        setServerInput(c.baseUrl);
        setEffectiveUrl(c.baseUrl);
        setRelayInput(c.relayUrl);
        setEffectiveRelay(c.relayUrl);
      })
      .catch((e) => setError(formatError(e)));
    void checkSession();
  }, [checkSession]);

  async function saveServer() {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const c = await cloud.setBaseUrl(serverInput);
      setServerInput(c.baseUrl);
      setEffectiveUrl(c.baseUrl);
      setRelayInput(c.relayUrl);
      setEffectiveRelay(c.relayUrl);
      setNotice("Server saved");
      // Sessions are keyed by server, so the new server starts signed out.
      await checkSession();
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function saveRelay() {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const c = await cloud.setRelayUrl(relayInput);
      setRelayInput(c.relayUrl);
      setEffectiveRelay(c.relayUrl);
      setNotice("Relay saved");
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function signIn() {
    setError(null);
    setNotice(null);
    setWarning(null);
    setBusy(true);
    try {
      const outcome = await cloud.login(email, password);
      setWarning(outcome.warning ?? null);
      if (outcome.mfaRequired) {
        setMfaToken(outcome.mfaToken ?? null);
        setNotice("Enter the 6-digit code from your authenticator.");
      } else {
        setUser(outcome.user ?? null);
        setSessionError(null);
        setPassword("");
        setNotice("Signed in");
      }
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    if (!mfaToken) return;
    setError(null);
    setBusy(true);
    try {
      const outcome = await cloud.mfaLogin(mfaToken, code);
      setWarning(outcome.warning ?? null);
      setUser(outcome.user);
      setSessionError(null);
      setMfaToken(null);
      setCode("");
      setPassword("");
      setNotice("Signed in");
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function renew() {
    setError(null);
    setNotice(null);
    setWarning(null);
    setBusy(true);
    try {
      const outcome = await cloud.refresh();
      setWarning(outcome.warning ?? null);
      setUser(outcome.user);
      setNotice("Session renewed — the previous token was revoked.");
    } catch (e) {
      setError(formatError(e));
      // The session may have expired elsewhere; re-check before showing it.
      await checkSession();
    } finally {
      setBusy(false);
    }
  }

  async function signOut() {
    setError(null);
    setNotice(null);
    setWarning(null);
    setBusy(true);
    try {
      await cloud.logout();
      setUser(null);
      setSessionError(null);
      setNotice("Signed out");
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {error && (
        <div className="error" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}
      {warning && (
        <div className="warn" style={{ marginBottom: 12 }}>
          {warning}
        </div>
      )}

      <div className="settings-grid">
        <section className="panel">
          <h2>Account</h2>
          {user ? (
            <>
              <p style={{ marginTop: 0 }}>
                Signed in as <strong>{user.email}</strong>
              </p>
              <div style={{ display: "flex", gap: 8 }}>
                <button className="btn" onClick={signOut} disabled={busy}>
                  Sign out
                </button>
                <button className="btn" onClick={renew} disabled={busy}>
                  Renew session
                </button>
              </div>
              <p style={{ color: "var(--muted)", fontSize: 12, marginTop: 10, marginBottom: 0 }}>
                Renewing revokes the current token and issues a new one — use it
                if the token may have leaked.
              </p>
            </>
          ) : sessionError ? (
            <>
              <p style={{ margin: 0, color: "var(--muted)" }}>
                Couldn't check your saved session. You may still be signed in —
                the server just didn't answer.
              </p>
              <div className="error" style={{ marginTop: 10 }}>
                {sessionError}
              </div>
              <div style={{ marginTop: 10 }}>
                <button className="btn" onClick={checkSession} disabled={busy}>
                  Retry
                </button>
              </div>
            </>
          ) : (
            <p style={{ color: "var(--muted)", margin: 0 }}>
              Not signed in. Sign in to sync devices and teams.
            </p>
          )}
          {notice && (
            <p style={{ color: "var(--muted)", fontSize: 12, marginTop: 12, marginBottom: 0 }}>
              {notice}
            </p>
          )}
        </section>

        <section className="panel">
          <h2>Server</h2>
          <div className="field">
            <label htmlFor="base-url">Backend URL</label>
            <input
              id="base-url"
              className="input"
              value={serverInput}
              onChange={(e) => setServerInput(e.target.value)}
              placeholder="http://127.0.0.1:8080"
              spellCheck={false}
            />
          </div>
          <div style={{ marginTop: 12 }}>
            <button className="btn btn-primary" onClick={saveServer} disabled={busy}>
              Save server
            </button>
          </div>
          <p style={{ color: "var(--muted)", fontSize: 12, marginTop: 12, marginBottom: 0 }}>
            {effectiveUrl ? `Effective: ${effectiveUrl}. ` : ""}
            <code>MUNNAVNC_API_URL</code> overrides this at launch. Each server
            keeps its own saved session.
          </p>

          <div className="field" style={{ marginTop: 18 }}>
            <label htmlFor="relay-url">Relay URL</label>
            <input
              id="relay-url"
              className="input"
              value={relayInput}
              onChange={(e) => setRelayInput(e.target.value)}
              placeholder="wss://relay.example.com"
              spellCheck={false}
            />
          </div>
          <div style={{ marginTop: 12 }}>
            <button className="btn btn-primary" onClick={saveRelay} disabled={busy}>
              Save relay
            </button>
          </div>
          <p style={{ color: "var(--muted)", fontSize: 12, marginTop: 12, marginBottom: 0 }}>
            {effectiveRelay ? `Effective: ${effectiveRelay}. ` : ""}
            <code>MUNNAVNC_RELAY_URL</code> overrides this at launch. The relay
            pairs the two ends of a session, so neither side needs an open port.
          </p>
        </section>

        {!user && (
          <section className="panel">
            <h2>{mfaToken ? "Two-factor code" : "Sign in"}</h2>
            {mfaToken ? (
              <>
                <div className="field">
                  <label htmlFor="code">Authenticator code</label>
                  <input
                    id="code"
                    className="input"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder="123456"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                  />
                </div>
                <div style={{ marginTop: 12, display: "flex", gap: 8 }}>
                  <button
                    className="btn btn-primary"
                    onClick={verify}
                    disabled={busy || code.length < 6}
                  >
                    Verify
                  </button>
                  <button
                    className="btn btn-ghost"
                    onClick={() => {
                      setMfaToken(null);
                      setCode("");
                      setNotice(null);
                    }}
                    disabled={busy}
                  >
                    Cancel
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="field">
                  <label htmlFor="email">Email</label>
                  <input
                    id="email"
                    className="input"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    autoComplete="username"
                  />
                </div>
                <div className="field" style={{ marginTop: 10 }}>
                  <label htmlFor="password">Password</label>
                  <input
                    id="password"
                    className="input"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    autoComplete="current-password"
                  />
                </div>
                <div style={{ marginTop: 12 }}>
                  <button
                    className="btn btn-primary"
                    onClick={signIn}
                    disabled={busy || !email || !password}
                  >
                    Sign in
                  </button>
                </div>
              </>
            )}
          </section>
        )}

        {user && <TeamsPanel user={user} />}
      </div>
    </>
  );
}

/**
 * Teams: the groups a device grant can be bound to.
 *
 * Sharing needs two accounts in the same team, so this is the piece that
 * makes the registry usable without a curl against the backend.
 */
function TeamsPanel({ user }: { user: CloudUser }) {
  const [teams, setTeams] = useState<Team[]>([]);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState<TeamDetail | null>(null);
  const [newName, setNewName] = useState("");
  const [memberEmail, setMemberEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  /** The team list could not be loaded: it is not an empty list. */
  const [teamsError, setTeamsError] = useState<string | null>(null);
  /** The member list could not be loaded: it is not an empty list. */
  const [detailError, setDetailError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** Member waiting to be removed, with their email for the prompt. */
  const [removing, setRemoving] = useState<{ userId: string; email: string } | null>(null);

  const loadTeams = useCallback(async () => {
    try {
      const list = await cloud.listTeams();
      setTeams(list);
      setTeamsError(null);
      setSelected((cur) => (cur && list.some((t) => t.id === cur) ? cur : list[0]?.id || ""));
    } catch (e) {
      setTeamsError(formatError(e));
      setError(formatError(e));
    }
  }, []);

  useEffect(() => {
    void loadTeams();
  }, [loadTeams]);

  useEffect(() => {
    if (!selected) {
      setDetail(null);
      setDetailError(null);
      return;
    }
    let cancelled = false;
    cloud
      .teamDetail(selected)
      .then((d) => {
        if (cancelled) return;
        setDetail(d);
        setDetailError(null);
      })
      .catch((e) => {
        if (cancelled) return;
        // A stale member list would still show a removed member.
        setDetail(null);
        setDetailError(formatError(e));
        setError(formatError(e));
      });
    return () => {
      cancelled = true;
    };
  }, [selected]);

  async function create() {
    setError(null);
    setBusy(true);
    try {
      const team = await cloud.createTeam(newName.trim());
      setNewName("");
      await loadTeams();
      setSelected(team.id);
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function addMember() {
    if (!selected) return;
    setError(null);
    setBusy(true);
    try {
      await cloud.addTeamMember(selected, memberEmail.trim());
      setMemberEmail("");
      setDetail(await cloud.teamDetail(selected));
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function removeMember(userId: string) {
    if (!selected) return;
    setError(null);
    setBusy(true);
    try {
      await cloud.removeTeamMember(selected, userId);
      setRemoving(null);
      const fresh = await cloud.teamDetail(selected);
      setDetail(fresh);
      // Leaving a team can leave you without it.
      if (!fresh.members.some((m) => m.email === user.email)) {
        await loadTeams();
      }
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  /** The caller may remove members when they administer the team, and anyone
   * may remove themselves. */
  const mayRemove = (role: string, email: string) =>
    role !== "owner" && (role === "admin" || email === user.email);

  return (
    <section className="panel">
      <h2>Teams</h2>
      {error && <div className="error" style={{ marginBottom: 10 }}>{error}</div>}

      {teamsError ? (
        <p className="muted" style={{ marginTop: 0 }}>
          Couldn't load your teams: {teamsError}
        </p>
      ) : teams.length === 0 ? (
        <p className="muted" style={{ marginTop: 0 }}>
          You are not in a team yet. A team is what makes a device shareable: a grant is
          bound to one team, and it ends when the other person leaves it.
        </p>
      ) : (
        <>
          <div className="field">
            <label htmlFor="team-pick">Team</label>
            <select
              id="team-pick"
              className="input"
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
            >
              {teams.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} — {t.role}
                </option>
              ))}
            </select>
          </div>

          {detailError ? (
            <p className="muted">Couldn't load the members: {detailError}</p>
          ) : (
            <div className="team-members">
              {detail?.members.map((m) => (
                <div className="team-member" key={m.userId}>
                  <span className="ellipsis">{m.email}</span>
                  <span className="badge">{m.role}</span>
                  {mayRemove(detail?.role ?? "member", m.email) && (
                    <button
                      className="btn btn-ghost btn-danger"
                      disabled={busy}
                      onClick={() => setRemoving({ userId: m.userId, email: m.email })}
                    >
                      Remove
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </>
      )}

      <div className="field" style={{ marginTop: 12 }}>
        <label htmlFor="team-name">New team</label>
        <input
          id="team-name"
          className="input"
          value={newName}
          placeholder="Studio"
          onChange={(e) => setNewName(e.target.value)}
        />
      </div>
      <div style={{ marginTop: 10 }}>
        <button
          className="btn btn-primary"
          disabled={busy || !newName.trim()}
          onClick={create}
        >
          Create team
        </button>
      </div>

      {selected && (
        <>
          <div className="field" style={{ marginTop: 14 }}>
            <label htmlFor="member-email">Add a member by email</label>
            <input
              id="member-email"
              className="input"
              type="email"
              value={memberEmail}
              placeholder="teammate@example.com"
              onChange={(e) => setMemberEmail(e.target.value)}
            />
          </div>
          <div style={{ marginTop: 10 }}>
            <button
              className="btn"
              disabled={busy || !memberEmail.trim()}
              onClick={addMember}
            >
              Add member
            </button>
          </div>
        </>
      )}

      {removing && (
        <div className="overlay" onClick={() => setRemoving(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>Remove {removing.email}?</h3>
            <p className="muted">
              They lose access to every device shared with them through this team, and
              the grants do not come back if they are added again.
            </p>
            <div className="modal-foot">
              <button className="btn" onClick={() => setRemoving(null)}>
                Cancel
              </button>
              <button
                className="btn btn-danger"
                onClick={() => removeMember(removing.userId)}
              >
                Remove member
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
