import { StrictMode, Suspense, lazy, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, NavLink, Navigate, Route, Routes } from 'react-router-dom';
import emblem from '../../assets/brand/emblem.svg';
import wordmark from '../../assets/brand/wordmark.svg';
import { displayName } from './format';
import { workbench } from './store';
import { useWorkbench } from './ui';
import './style.css';

const Operations = lazy(() => import('./Operations'));
const Telemetry = lazy(() => import('./Telemetry'));
const Incidents = lazy(() => import('./Incidents'));
const Evaluation = lazy(() => import('./Evaluation'));
const Experiments = lazy(() => import('./Experiments'));
const links = [
  ['operations', 'Operations', 'wave'], ['telemetry', 'Telemetry', 'bars'],
  ['incidents', 'Incidents', 'incident'], ['evaluation', 'Evaluation', 'check'],
  ['experiments', 'Experiments', 'layers'],
];

function Login() {
  const state = useWorkbench();
  const input = useRef<HTMLInputElement>(null);
  return <main id="main" className="login">
    <div className="gate">
      <img src={emblem} alt="" width="54" height="54" />
      <h1>Connect to the local engine</h1>
      <p>Paste the credential from the private file printed by <code>machinarch serve</code>.</p>
      <form onSubmit={event => {
        event.preventDefault();
        const token = input.current?.value.trim();
        if (input.current) input.current.value = '';
        if (token) void workbench.authenticate(token);
      }}>
        <label>Local bearer credential<input ref={input} type="password" autoComplete="off" spellCheck={false}
          required minLength={16} maxLength={256} placeholder="Paste credential" /></label>
        <button className="primary" disabled={state.connection === 'loading'}>{state.connection === 'loading' ? 'Connecting' : 'Connect'}</button>
      </form>
      <p className="note">The credential stays in this tab’s memory. Refreshing the page requires reconnecting.</p>
    </div>
  </main>;
}

function Workstation() {
  const state = useWorkbench();
  return <>
    <a className="skip" href="#main">Skip to workspace</a>
    <header className="masthead">
      <img className="wordmark" src={wordmark} alt="Machinarch" width="172" height="44" />
      <div className="system-status">
        <div className="connection"><i className={state.connection === 'connected' ? 'ready' : 'attention'} />
          <span>{displayName(state.connection)}</span></div>
        <div className="system-value"><span>Dataset</span><strong>{state.session?.dataset === 'metropt3' ? 'MetroPT-3' : state.session ? 'Synthetic' : 'None'}</strong></div>
        <div className="system-value"><span>Replay</span><strong>{state.session ? displayName(state.session.status) : 'Idle'}</strong></div>
      </div>
      <div className="mast-actions">
        <span className="mono version">v{state.engine?.version ?? '0.1.0'}</span>
        {state.engine && <button className="compact" onClick={() => workbench.lock()}>Lock</button>}
      </div>
    </header>
    <div className="shell">
      <aside className="rail">
        <nav aria-label="Workstation">{links.map(([path, label, icon]) =>
          <NavLink key={path} to={'/' + path} aria-disabled={!state.engine}>
            <span className={'nav-icon ' + icon} aria-hidden="true" /><span>{label}</span>
          </NavLink>)}</nav>
        <div className="rail-foot"><strong>Local workstation</strong><span>Industrial Machine Intelligence</span></div>
      </aside>
      <div className="workspace">
        {state.notice && <div className="global-notice" role="alert">{state.notice}</div>}
        {!state.engine ? <Login /> : <Suspense fallback={<p className="notice" role="status">Loading workspace</p>}>
          <Routes>
            <Route path="/operations" element={<Operations />} />
            <Route path="/telemetry" element={<Telemetry />} />
            <Route path="/incidents" element={<Incidents />} />
            <Route path="/evaluation" element={<Evaluation />} />
            <Route path="/experiments" element={<Experiments />} />
            <Route path="*" element={<Navigate to="/operations" replace />} />
          </Routes>
        </Suspense>}
      </div>
    </div>
  </>;
}

const root = document.getElementById('root');
if (!root) throw new Error('Missing workstation root');
if (location.pathname === '/') history.replaceState(null, '', '/operations');
createRoot(root).render(<StrictMode><BrowserRouter><Workstation /></BrowserRouter></StrictMode>);
