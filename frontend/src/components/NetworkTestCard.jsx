import { useState } from 'react';
import axios from 'axios';
import { X, Check, Loader2, Activity } from 'lucide-react';
import { getRtcConfig, getErrorMessage } from '../lib/client';
import { gatherIceCandidateTypes } from '../lib/rtc';

const NetworkTestCard = () => {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState(null);
  const [testError, setTestError] = useState('');

  const runTest = async () => {
    setTesting(true);
    setResult(null);
    setTestError('');
    try {
      const config = await getRtcConfig();
      const serverCheckPromise = axios
        .get('/api/turn-check')
        .then((response) => response.data)
        .catch((error) => ({ error: getErrorMessage(error, 'Server check unavailable.') }));
      const directTypes = await gatherIceCandidateTypes(config.ice_servers, 'all');
      const relayTypes = config.turn_enabled
        ? await gatherIceCandidateTypes(config.ice_servers, 'relay')
        : new Set();
      const serverCheck = await serverCheckPromise;
      const serverOk = serverCheck && !serverCheck.error;
      setResult({
        stun: directTypes.has('srflx') || directTypes.has('prflx'),
        turn: relayTypes.has('relay'),
        turnEnabled: Boolean(config.turn_enabled),
        serverTurn: serverOk ? Boolean(serverCheck.turn_working) : null,
        serverError: serverCheck?.error || null,
        checkerVersion: serverOk ? serverCheck.checker_version : null,
        credentialsSource: (serverOk && serverCheck.credentials_source) || config.credentials_source || null,
        meteredError: (serverOk && serverCheck.metered_error) || null,
        serverResults: serverOk && Array.isArray(serverCheck.results) ? serverCheck.results : null,
      });
    } catch (error) {
      setTestError(getErrorMessage(error, 'Could not run the network test.'));
    } finally {
      setTesting(false);
    }
  };

  const rows = result
    ? [
        {
          label: 'Direct path (STUN)',
          ok: result.stun,
          okText: 'Your device can discover its public route.',
          failText: 'Direct discovery blocked — calls will use the relay.',
        },
        {
          label: 'Relay path (TURN) from this device',
          ok: result.turnEnabled ? result.turn : null,
          okText: 'Relay reachable — calls connect even on strict hostel/campus WiFi.',
          failText: result.turnEnabled
            ? 'Relay unreachable from this network. Calls may fail on strict firewalls.'
            : 'TURN is not configured on the server.',
        },
        {
          label: 'TURN credentials (checked by server)',
          ok: result.serverTurn,
          okText: 'Server confirmed a real relay allocation with your credentials.',
          failText: result.serverTurn === null
            ? result.serverError || 'Server check unavailable.'
            : 'Server could not allocate a relay — check TURN credentials/quota.',
        },
      ]
    : [];

  const credentialsSourceLabel =
    result?.credentialsSource === 'metered_api'
      ? 'Metered API (auto-fetched, always valid)'
      : result?.credentialsSource === 'static_env'
        ? 'static environment variables'
        : null;

  const verdictOk = result && (result.turn || result.serverTurn) && result.stun !== false;

  return (
    <div className="card-brutal mt-8">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-3">
            <Activity className="h-7 w-7 text-secondary" strokeWidth={2.5} />
            <h3 className="font-heading text-xl font-bold">Connection Test</h3>
          </div>
          <p className="mt-1 text-sm text-text-secondary">
            10-second check that video calls will work from this network — including through strict campus firewalls.
          </p>
        </div>
        <button
          data-testid="network-test-btn"
          onClick={runTest}
          disabled={testing}
          className="btn-brutal bg-surface w-full sm:w-auto"
        >
          {testing ? (
            <span className="flex items-center gap-2">
              <Loader2 className="h-5 w-5 animate-spin" /> Testing...
            </span>
          ) : (
            'Test my connection'
          )}
        </button>
      </div>

      {testError && (
        <div className="mt-4 border-2 border-red-500 bg-red-100 px-4 py-3 text-sm text-red-700">
          {testError}
        </div>
      )}

      {result && (
        <div className="mt-5 space-y-3">
          <div
            className={`border-2 border-border px-4 py-3 font-bold shadow-brutal ${
              verdictOk ? 'bg-accent-mint' : 'bg-accent-yellow'
            }`}
          >
            {verdictOk
              ? 'You are ready to call from this network.'
              : 'Some paths are limited on this network — see details below.'}
          </div>
          {rows.map((row) => (
            <div key={row.label} className="flex items-start gap-3 border-2 border-border bg-background px-4 py-3">
              {row.ok ? (
                <Check className="mt-0.5 h-5 w-5 shrink-0 text-green-600" strokeWidth={3} />
              ) : (
                <X className="mt-0.5 h-5 w-5 shrink-0 text-red-500" strokeWidth={3} />
              )}
              <div>
                <p className="text-sm font-bold">{row.label}</p>
                <p className="text-sm text-text-secondary">{row.ok ? row.okText : row.failText}</p>
              </div>
            </div>
          ))}

          {(credentialsSourceLabel || result.serverResults) && (
            <div className="border-2 border-border bg-white/70 px-4 py-3">
              <p className="mb-2 text-xs font-bold uppercase tracking-widest text-text-secondary">
                {result.checkerVersion ? `Server checker v${result.checkerVersion}` : 'Server checker'}
                {credentialsSourceLabel ? ` · credentials: ${credentialsSourceLabel}` : ''}
              </p>
              {result.credentialsSource === 'static_env' && (
                <p className="mb-2 text-xs font-bold text-red-600">
                  Metered API credentials are NOT active — the server fell back to static env vars.
                  {result.meteredError ? ` Reason: ${result.meteredError}` : ' Check METERED_APP_NAME and METERED_API_KEY.'}
                </p>
              )}
              {result.serverResults?.map((serverResult) => (
                <p key={serverResult.url} className="break-all text-xs text-text-secondary">
                  <span className={serverResult.ok ? 'font-bold text-green-600' : 'font-bold text-red-500'}>
                    {serverResult.ok ? '✓' : '✗'}
                  </span>{' '}
                  {serverResult.url} — {serverResult.detail}
                  {serverResult.hint ? ` (${serverResult.hint})` : ''}
                  {typeof serverResult.rtt_ms === 'number' ? ` · ${serverResult.rtt_ms}ms` : ''}
                </p>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export { NetworkTestCard };
