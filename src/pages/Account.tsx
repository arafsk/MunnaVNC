import { useEffect, useState } from "react";
import type { CloudConfig, CloudUser } from "../types";
import { cloud } from "../lib/cloud";
import { formatError } from "../lib/api";

export default function Account() {
  const [config, setConfig] = useState<CloudConfig | null>(null);
  const [baseUrl, setBaseUrl] = useState("");
  const [user, setUser] = useState<CloudUser | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    cloud
      .config()
      .then((c) => {
        setConfig(c);
        setBaseUrl(c.baseUrl);
      })
      .catch((e) => setError(formatError(e)));
    cloud
      .me()
      .then(setUser)
      .catch((e) => setError(formatError(e)));
  }, []);

  async function saveServer() {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const c = await cloud.setBaseUrl(baseUrl);
      setConfig(c);
      setBaseUrl(c.baseUrl);
      setNotice("Server URL saved");
    } catch (e) {
      setError(formatError(e));
    } finally {
      setBusy(false);
    }
  }

  async function signIn() {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const outcome = await cloud.login(email, password);
      if (outcome.mfaRequired) {
        setMfaToken(outcome.mfaToken ?? null);
        setNotice("Enter the 6-digit code from your authenticator.");
      } else {
        setUser(outcome.user ?? null);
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
      const u = await cloud.mfaLogin(mfaToken, code);
      setUser(u);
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

  async function signOut() {
    setError(null);
    setBusy(true);
    try {
      await cloud.logout();
      setUser(null);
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

      <div className="settings-grid">
        <section className="panel">
          <h2>Account</h2>
          {user ? (
            <>
              <p style={{ marginTop: 0 }}>
                Signed in as <strong>{user.email}</strong>
              </p>
              <button className="btn" onClick={signOut} disabled={busy}>
                Sign out
              </button>
            </>
          ) : (
            <p style={{ color: "var(--muted)", margin: 0 }}>
              Not signed in. Sign in to sync devices and teams.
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
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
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
            {config ? `Effective: ${config.baseUrl}. ` : ""}
            <code>MUNNAVNC_API_URL</code> overrides this at launch.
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
            {notice && (
              <p style={{ color: "var(--muted)", fontSize: 12, marginTop: 12, marginBottom: 0 }}>
                {notice}
              </p>
            )}
          </section>
        )}
      </div>
    </>
  );
}
