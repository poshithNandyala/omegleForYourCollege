import { useState, useEffect, useRef } from 'react';
import { motion } from 'framer-motion';
import axios from 'axios';
import { Users, Wifi, Building2, Globe } from 'lucide-react';
import { MATCH_POLL_INTERVAL_MS, MATCH_WAIT_TIMEOUT_MS, MATCH_FOUND_EVENT, getMatchPurpose, normalizeMatchPurpose, readStoredMatchPurpose, storeMatchPurpose, getErrorMessage } from '../lib/client';
import { deriveSameNetworkFingerprint } from '../lib/rtc';
import { useAuth } from '../auth/AuthProvider';
import { NetworkTestCard } from './NetworkTestCard';
import { PurposePicker } from './PurposePicker';
import { VideoCall } from './VideoCall';

const ConnectTab = () => {
  const { user } = useAuth();
  const [mode, setMode] = useState(null);
  const [purpose, setPurpose] = useState(readStoredMatchPurpose);
  const [activePurpose, setActivePurpose] = useState(null);
  const [matching, setMatching] = useState(false);
  const [matchedUser, setMatchedUser] = useState(null);
  const [callId, setCallId] = useState(null);
  const [inCall, setInCall] = useState(false);
  const [isInitiator, setIsInitiator] = useState(false);
  const [matchError, setMatchError] = useState('');
  const [skipNotice, setSkipNotice] = useState('');
  const pollTimeoutRef = useRef(null);
  const pollNowRef = useRef(null);
  const isCancelledRef = useRef(false);
  const modeRef = useRef(null);
  const purposeRef = useRef(null);

  const choosePurpose = (value) => {
    const nextPurpose = normalizeMatchPurpose(value);
    setPurpose(nextPurpose);
    storeMatchPurpose(nextPurpose);
  };

  const clearPendingPoll = () => {
    if (pollTimeoutRef.current) {
      clearTimeout(pollTimeoutRef.current);
      pollTimeoutRef.current = null;
    }
  };

  useEffect(() => () => {
    isCancelledRef.current = true;
    pollNowRef.current = null;
    clearPendingPoll();
  }, []);

  useEffect(() => {
    const handleMatchFound = () => pollNowRef.current?.();
    window.addEventListener(MATCH_FOUND_EVENT, handleMatchFound);
    return () => window.removeEventListener(MATCH_FOUND_EVENT, handleMatchFound);
  }, []);

  const connectionModes = [
    {
      id: 'same_college',
      title: 'Same College',
      desc: `Connect with ${user?.college} students`,
      icon: Building2,
      color: 'bg-accent-mint',
    },
    {
      id: 'same_wifi',
      title: 'Same Network',
      desc: 'Best effort for campus WiFi or local LAN users',
      icon: Wifi,
      color: 'bg-accent-yellow',
    },
    {
      id: 'cross_college',
      title: 'Cross College',
      desc: 'Meet students from other colleges',
      icon: Globe,
      color: 'bg-accent-lilac',
    },
  ];

  const startMatching = async (selectedMode, selectedPurpose = purpose) => {
    const searchPurpose = normalizeMatchPurpose(selectedPurpose);
    clearPendingPoll();
    isCancelledRef.current = false;
    setMatchError('');
    setMode(selectedMode);
    modeRef.current = selectedMode;
    purposeRef.current = searchPurpose;
    setActivePurpose(searchPurpose);
    setMatching(true);
    const networkFingerprint = selectedMode === 'same_wifi'
      ? await deriveSameNetworkFingerprint()
      : null;
    const startedAt = Date.now();

    const pollMatch = async () => {
      if (isCancelledRef.current) {
        return;
      }

      try {
        const requestBody = {
          mode: selectedMode,
          purpose: searchPurpose,
        };

        if (networkFingerprint) {
          requestBody.network_fingerprint = networkFingerprint;
        }

        const { data } = await axios.post('/api/match/find', requestBody);

        if (data.status === 'matched') {
          clearPendingPoll();
          pollNowRef.current = null;
          setSkipNotice('');
          setMatchedUser(data.matched_user);
          setCallId(data.call_id);
          setIsInitiator(Boolean(data.is_initiator));
          setActivePurpose(normalizeMatchPurpose(data.purpose || searchPurpose));
          setMatching(false);
          setInCall(true);
          return;
        }

        if (Date.now() - startedAt >= MATCH_WAIT_TIMEOUT_MS) {
          // Leave the queue so nobody is paired with a user who stopped waiting.
          pollNowRef.current = null;
          axios.post('/api/match/cancel').catch(() => {});
          setMatching(false);
          setMode(null);
          modeRef.current = null;
          setSkipNotice('');
          setMatchError('No one is available right now. Try again in a minute.');
          return;
        }

        pollTimeoutRef.current = setTimeout(pollMatch, MATCH_POLL_INTERVAL_MS);
      } catch (err) {
        pollNowRef.current = null;
        if (err.response?.status === 401) {
          console.error('Matching unauthorized, stopping polling.');
          clearPendingPoll();
          setMatching(false);
          setMode(null);
          return;
        }

        console.error('Matching error:', err);
        clearPendingPoll();
        setMatchError(getErrorMessage(err, 'Could not start matching. Check backend reachability and try again.'));
        setMatching(false);
        setMode(null);
      }
    };

    // Poll at once when the server pushes match_found, but only between
    // polls (a pending timer means no request is in flight).
    pollNowRef.current = () => {
      if (pollTimeoutRef.current && !isCancelledRef.current) {
        clearPendingPoll();
        void pollMatch();
      }
    };
    await pollMatch();
  };

  const cancelMatching = async () => {
    isCancelledRef.current = true;
    pollNowRef.current = null;
    clearPendingPoll();
    try {
      await axios.post('/api/match/cancel');
    } catch (e) { }
    setMatching(false);
    setMode(null);
    modeRef.current = null;
    purposeRef.current = null;
    setActivePurpose(null);
    setSkipNotice('');
  };

  const endCall = () => {
    setInCall(false);
    setMatchedUser(null);
    setCallId(null);
    setMode(null);
    modeRef.current = null;
    purposeRef.current = null;
    setActivePurpose(null);
    setIsInitiator(false);
    setSkipNotice('');
  };

  // Quick skip: drop the current call and requeue instantly in the
  // same mode and purpose, without bouncing back to mode selection.
  const skipToNext = (reason) => {
    const currentMode = modeRef.current;
    const currentPurpose = purposeRef.current || purpose;
    setInCall(false);
    setMatchedUser(null);
    setCallId(null);
    setIsInitiator(false);

    if (!currentMode) {
      endCall();
      return;
    }

    setSkipNotice(
      reason === 'peer_left'
        ? 'They moved on. Finding you someone new...'
        : 'Skipped. Finding your next match...'
    );
    void startMatching(currentMode, currentPurpose);
  };

  const activePurposeInfo = getMatchPurpose(activePurpose);

  if (inCall && matchedUser) {
    return (
      <VideoCall
        matchedUser={matchedUser}
        callId={callId}
        mode={mode}
        purpose={activePurpose}
        isInitiator={isInitiator}
        onEndCall={endCall}
        onSkip={skipToNext}
      />
    );
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -20 }}
    >
      {matching ? (
        <div className="card-brutal px-4 py-10 text-center sm:px-6 sm:py-16">
          <div className="w-24 h-24 mx-auto mb-6 relative">
            <div className="absolute inset-0 border-4 border-primary rounded-full animate-ping opacity-25"></div>
            <div className="absolute inset-0 border-4 border-primary rounded-full animate-pulse"></div>
            <div className="absolute inset-4 bg-primary rounded-full flex items-center justify-center">
              <Users className="w-8 h-8 text-text-primary" strokeWidth={2.5} />
            </div>
          </div>

          <h2 className="font-heading mb-4 text-2xl font-bold sm:text-3xl">
            {skipNotice ? 'Finding your next match...' : 'Finding your match...'}
          </h2>
          {skipNotice && (
            <p className="mb-2 font-bold text-secondary">{skipNotice}</p>
          )}
          {activePurposeInfo && (
            <div
              data-testid="matching-purpose"
              className="mb-3 inline-flex items-center gap-2 border-2 border-border bg-surface px-3 py-1.5 text-sm font-bold shadow-brutal"
            >
              <activePurposeInfo.icon className="h-4 w-4" strokeWidth={2.5} />
              {activePurposeInfo.label}
            </div>
          )}
          <p className="mb-8 text-sm text-text-secondary sm:text-base">
            Looking for someone in {mode === 'same_college' ? user?.college : mode === 'same_wifi' ? 'your network' : 'other colleges'}
            {activePurposeInfo ? ' who also chose this purpose' : ''}
          </p>

          <button
            data-testid="cancel-matching-btn"
            onClick={cancelMatching}
            className="btn-brutal bg-surface w-full sm:w-auto"
          >
            Cancel
          </button>
        </div>
      ) : (
        <>
          {matchError && (
            <div className="bg-red-100 border-2 border-red-500 p-4 mb-6 text-red-700">
              {matchError}
            </div>
          )}

          <section className="mb-8">
            <p className="mb-1 text-xs font-bold uppercase tracking-[0.24em] text-text-secondary">Step 1</p>
            <h2 id="purpose-heading" className="font-heading text-2xl font-black sm:text-3xl">What are you here for?</h2>
            <p className="mb-5 mt-1 text-sm text-text-secondary sm:text-base">
              Pick one. You will only be matched with students who picked the same.
            </p>
            <PurposePicker value={purpose} onChange={choosePurpose} />
          </section>

          <p className="mb-1 text-xs font-bold uppercase tracking-[0.24em] text-text-secondary">Step 2</p>
          <h2 className="mb-6 font-heading text-2xl font-black sm:text-3xl">Choose Connection Mode</h2>

          <div className="grid gap-4 md:grid-cols-3 md:gap-6">
            {connectionModes.map((connMode) => (
              <motion.button
                key={connMode.id}
                data-testid={`connect-${connMode.id}`}
                onClick={() => startMatching(connMode.id)}
                whileHover={{ y: -4 }}
                className={`${connMode.color} flex min-h-[184px] w-full flex-col justify-between border-2 border-border p-5 text-left shadow-brutal transition-all sm:min-h-[220px] sm:p-7`}
              >
                <div>
                  <connMode.icon className="mb-3 h-10 w-10 sm:mb-4 sm:h-12 sm:w-12" strokeWidth={2.5} />
                  <h3 className="mb-2 font-heading text-lg font-bold sm:text-xl">{connMode.title}</h3>
                </div>
                <p className="text-sm leading-relaxed text-text-secondary sm:text-base">{connMode.desc}</p>
              </motion.button>
            ))}
          </div>

          <p className="mt-5 text-sm leading-relaxed text-text-secondary">
            Same Network uses your request IP and, when the browser exposes it, a hashed local subnet fingerprint.
            Browsers do not expose the actual WiFi SSID.
          </p>

          <NetworkTestCard />
        </>
      )}
    </motion.div>
  );
};

export { ConnectTab };
