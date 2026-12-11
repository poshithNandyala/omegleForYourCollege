import React, { useState, useEffect, createContext, useContext, useRef, useCallback } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useNavigate, useLocation } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import { io } from 'socket.io-client';
import axios from 'axios';
import {
  Users, Video, Phone, PhoneOff, Mic, MicOff, VideoOff,
  MessageSquare, UserPlus, History, Settings, LogOut,
  Wifi, Building2, Globe, Heart, Briefcase, BookOpen,
  Sparkles, Send, X, Check, Loader2, ChevronRight,
  ShieldAlert, Ban, Flag, Bell, Radio,
  SkipForward, ScreenShare, ScreenShareOff, Activity,
  ArrowLeft, Eye, EyeOff, MessagesSquare, Rocket
} from 'lucide-react';

const trimTrailingSlash = (value) => value.replace(/\/+$/, '');

const resolveDefaultApiUrl = () => {
  if (typeof window === 'undefined') {
    return 'http://localhost:8001';
  }

  const protocol = window.location.protocol === 'https:' ? 'https:' : 'http:';
  return `${protocol}//${window.location.hostname}:8001`;
};

const API_URL = trimTrailingSlash(process.env.REACT_APP_BACKEND_URL || resolveDefaultApiUrl());
const MATCH_POLL_INTERVAL_MS = 650;
const MATCH_WAIT_TIMEOUT_MS = 60000;
// Call durations are recorded by the server in whole seconds.
export const formatCallDuration = (seconds) => {
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) {
    return `${total} s`;
  }
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
};

const MATCH_FOUND_EVENT = 'rubaru:match_found';

// What a student is here for. Each search uses one purpose and the server
// only pairs students who chose the same one (backend MATCH_PURPOSES).
export const MATCH_PURPOSES = [
  { id: 'general', label: 'General Chat', desc: 'Make friends and talk about anything', icon: MessagesSquare },
  { id: 'study', label: 'Study Together', desc: 'Subjects, doubts and exam prep', icon: BookOpen },
  { id: 'career', label: 'Career & Placements', desc: 'Internships, interviews and career advice', icon: Briefcase },
  { id: 'projects', label: 'Projects & Startups', desc: 'Teammates for projects, hackathons and ideas', icon: Rocket },
];
export const DEFAULT_MATCH_PURPOSE = 'general';
const MATCH_PURPOSE_STORAGE_KEY = 'rubaru_match_purpose';

export const getMatchPurpose = (value) => MATCH_PURPOSES.find((option) => option.id === value) || null;
export const normalizeMatchPurpose = (value) => (getMatchPurpose(value) ? value : DEFAULT_MATCH_PURPOSE);

const readStoredMatchPurpose = () => {
  try {
    return normalizeMatchPurpose(window.localStorage.getItem(MATCH_PURPOSE_STORAGE_KEY));
  } catch (error) {
    return DEFAULT_MATCH_PURPOSE;
  }
};

const storeMatchPurpose = (value) => {
  try {
    window.localStorage.setItem(MATCH_PURPOSE_STORAGE_KEY, value);
  } catch (error) { }
};
const SOCKET_URL = API_URL.replace('https://', 'wss://').replace('http://', 'ws://');
const DEFAULT_ICE_SERVERS = [
  { urls: 'stun:stun.l.google.com:19302' },
  { urls: 'stun:stun1.l.google.com:19302' },
];

// Axios config
axios.defaults.withCredentials = true;
axios.defaults.baseURL = API_URL;

const getRtcConfig = async () => {
  try {
    const { data } = await axios.get('/api/rtc-config');
    if (Array.isArray(data.ice_servers) && data.ice_servers.length > 0) {
      return data;
    }
  } catch (error) {
    console.error('RTC config error:', error);
  }

  return {
    ice_servers: DEFAULT_ICE_SERVERS,
    turn_enabled: false,
    turn_required: false,
  };
};

const getErrorMessage = (error, fallback) =>
  error?.response?.data?.detail || error?.message || fallback;

// The "Continue with Google" button redirects to Emergent's hosted OAuth,
// which only works on Emergent-provisioned deployments. Keep it hidden unless
// explicitly enabled so standalone demos never hit a broken external redirect.
// The /auth/callback route and backend /api/auth/google/callback stay intact.
export const isGoogleOAuthEnabled = () => process.env.REACT_APP_ENABLE_GOOGLE_OAUTH === 'true';

// Gather ICE candidates with the given policy and report which candidate
// types appeared ('host', 'srflx', 'relay'...). Used by the network test.
const gatherIceCandidateTypes = (iceServers, policy, timeoutMs = 9000) =>
  new Promise((resolve) => {
    const foundTypes = new Set();
    let peerConnection;
    try {
      peerConnection = new RTCPeerConnection({ iceServers, iceTransportPolicy: policy });
    } catch (error) {
      console.debug('Network test peer error:', error);
      resolve(foundTypes);
      return;
    }

    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timerId);
      try {
        peerConnection.close();
      } catch (error) {
        console.debug('Network test close error:', error);
      }
      resolve(foundTypes);
    };
    const timerId = setTimeout(finish, timeoutMs);

    peerConnection.onicecandidate = (event) => {
      if (!event.candidate) {
        finish();
        return;
      }
      const match = event.candidate.candidate.match(/\btyp\s+([a-z]+)/i);
      if (match) {
        foundTypes.add(match[1]);
      }
      // Stop early once we have proof of the path we're probing for.
      if (policy === 'relay' && foundTypes.has('relay')) {
        finish();
      }
    };

    peerConnection.createDataChannel('rubaru-network-test');
    peerConnection
      .createOffer()
      .then((offer) => peerConnection.setLocalDescription(offer))
      .catch(finish);
  });

const summarizeTrack = (track) => {
  if (!track) {
    return null;
  }

  return {
    id: track.id,
    kind: track.kind,
    enabled: track.enabled,
    muted: track.muted,
    readyState: track.readyState,
    label: track.label,
  };
};

const summarizeDailyParticipant = (participant) => {
  if (!participant) {
    return null;
  }

  return {
    session_id: participant.session_id,
    user_id: participant.user_id,
    user_name: participant.user_name,
    local: participant.local,
    audio: summarizeTrack(participant?.tracks?.audio?.persistentTrack || participant?.tracks?.audio?.track || null),
    video: summarizeTrack(participant?.tracks?.video?.persistentTrack || participant?.tracks?.video?.track || null),
  };
};

const extractIceCandidateType = (candidateString) => {
  if (!candidateString) {
    return null;
  }
  const match = candidateString.match(/\btyp\s+([a-z]+)/i);
  return match?.[1] || null;
};

const summarizeIceCandidate = (candidate) => {
  if (!candidate) {
    return null;
  }

  return {
    candidateType: extractIceCandidateType(candidate.candidate),
    sdpMid: candidate.sdpMid,
    sdpMLineIndex: candidate.sdpMLineIndex,
    candidate: candidate.candidate,
  };
};

const ensureVideoPlayback = (videoElement) => {
  if (!videoElement?.play) {
    return;
  }

  const playPromise = videoElement.play();
  if (playPromise && typeof playPromise.catch === 'function') {
    playPromise.catch((error) => {
      console.debug('Video playback pending user gesture:', error);
    });
  }
};

const hashText = async (value) => {
  if (!value) {
    return null;
  }

  if (!window.crypto?.subtle || typeof TextEncoder === 'undefined') {
    return btoa(value).replace(/=/g, '').slice(0, 32);
  }

  const buffer = await window.crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
  return Array.from(new Uint8Array(buffer))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('')
    .slice(0, 32);
};

const extractPrivateSubnet = (candidateString) => {
  const matches = candidateString.match(/\b(?:\d{1,3}\.){3}\d{1,3}\b/g);
  if (!matches) {
    return null;
  }

  for (const ipAddress of matches) {
    const octets = ipAddress.split('.').map(Number);
    if (octets.length !== 4 || octets.some((octet) => Number.isNaN(octet) || octet < 0 || octet > 255)) {
      continue;
    }

    const [first, second, third] = octets;
    const isPrivate =
      first === 10 ||
      (first === 172 && second >= 16 && second <= 31) ||
      (first === 192 && second === 168);

    if (isPrivate) {
      return `${first}.${second}.${third}`;
    }
  }

  return null;
};

const extractPrivateIpv6Prefix = (candidateString) => {
  const matches = candidateString.match(/\b(?:[a-f0-9]{0,4}:){2,7}[a-f0-9]{0,4}\b/gi);
  if (!matches) {
    return null;
  }

  for (const candidate of matches) {
    const normalized = candidate.toLowerCase();
    if (normalized.startsWith('fe80:') || normalized.startsWith('fc') || normalized.startsWith('fd')) {
      return normalized.split(':').slice(0, 4).join(':');
    }
  }

  return null;
};

const extractLocalNetworkSignature = (source) => {
  if (!source) {
    return null;
  }

  const ipv4Subnet = extractPrivateSubnet(source);
  if (ipv4Subnet) {
    return ipv4Subnet;
  }

  return extractPrivateIpv6Prefix(source);
};

const deriveSameNetworkFingerprint = async () => {
  if (typeof window === 'undefined' || typeof RTCPeerConnection === 'undefined') {
    return null;
  }

  return new Promise((resolve) => {
    let settled = false;
    let detectedSubnet = null;
    const peerConnection = new RTCPeerConnection({
      iceServers: DEFAULT_ICE_SERVERS,
    });

    const finish = async (subnet) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timeoutId);
      peerConnection.onicecandidate = null;
      try {
        peerConnection.close();
      } catch (error) {
        console.debug('Network probe close error:', error);
      }

      if (!subnet) {
        resolve(null);
        return;
      }

      try {
        resolve(await hashText(`same-network:${subnet}`));
      } catch (error) {
        console.debug('Network probe hash error:', error);
        resolve(null);
      }
    };

    const timeoutId = window.setTimeout(() => {
      void finish(detectedSubnet);
    }, 3500);

    peerConnection.createDataChannel('rubaru-network-probe');
    peerConnection.onicecandidate = (event) => {
      if (!event.candidate) {
        const sdpSubnet = extractLocalNetworkSignature(peerConnection.localDescription?.sdp || '');
        if (!detectedSubnet && sdpSubnet) {
          detectedSubnet = sdpSubnet;
        }
        void finish(detectedSubnet);
        return;
      }

      const candidate = event.candidate;
      const subnet =
        extractLocalNetworkSignature(candidate.address || '') ||
        extractLocalNetworkSignature(candidate.relatedAddress || '') ||
        extractLocalNetworkSignature(candidate.candidate || '');
      if (subnet) {
        detectedSubnet = subnet;
        void finish(subnet);
      }
    };

    peerConnection
      .createOffer()
      .then((offer) => peerConnection.setLocalDescription(offer))
      .catch(() => {
        void finish(null);
      });
  });
};

const setAuthHeader = (token) => {
  if (token) {
    axios.defaults.headers.common.Authorization = `Bearer ${token}`;
  } else {
    delete axios.defaults.headers.common.Authorization;
  }
};

const storeAccessToken = (token) => {
  if (token) {
    localStorage.setItem('access_token', token);
  } else {
    localStorage.removeItem('access_token');
  }
  setAuthHeader(token);
};

// Access tokens are short-lived; the HttpOnly refresh cookie renews them.
// Concurrent callers share one in-flight refresh so the rotating refresh
// token is presented only once.
const ACCESS_TOKEN_REFRESH_MARGIN_MS = 60 * 1000;
const AUTH_ROUTES_WITHOUT_REFRESH = /\/api\/auth\/(login|register|refresh|logout|send-otp|verify-otp|forgot-password|reset-password|google)/;
let refreshInFlight = null;

export const readTokenExpiryMs = (token) => {
  try {
    const payload = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    return JSON.parse(atob(payload)).exp * 1000;
  } catch (error) {
    return 0;
  }
};

export const refreshAccessToken = () => {
  if (!refreshInFlight) {
    refreshInFlight = axios
      .post('/api/auth/refresh', null, { skipAuthRefresh: true })
      .then(({ data }) => {
        storeAccessToken(data.access_token);
        return data.access_token;
      })
      .finally(() => {
        refreshInFlight = null;
      });
  }
  return refreshInFlight;
};

// Token for the Socket.IO register_user handshake, renewed first if it is
// about to expire (a socket cannot retry a request the way axios can).
const getFreshAccessToken = async () => {
  const token = localStorage.getItem('access_token');
  if (token && readTokenExpiryMs(token) - Date.now() > ACCESS_TOKEN_REFRESH_MARGIN_MS) {
    return token;
  }
  try {
    return await refreshAccessToken();
  } catch (error) {
    return token;
  }
};

axios.interceptors.response.use(undefined, async (error) => {
  const original = error?.config;
  if (
    error?.response?.status !== 401
    || !original
    || original.skipAuthRefresh
    || original.retriedAfterRefresh
    || AUTH_ROUTES_WITHOUT_REFRESH.test(original.url || '')
  ) {
    throw error;
  }

  let token;
  try {
    token = await refreshAccessToken();
  } catch (refreshError) {
    throw error;
  }
  original.retriedAfterRefresh = true;
  if (original.headers && typeof original.headers.set === 'function') {
    original.headers.set('Authorization', `Bearer ${token}`);
  } else {
    original.headers = { ...(original.headers || {}), Authorization: `Bearer ${token}` };
  }
  return axios(original);
});

// Auth Context
const AuthContext = createContext(null);

export const useAuth = () => useContext(AuthContext);

const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  const checkAuth = useCallback(async () => {
    // Skip if processing OAuth callback
    if (window.location.hash?.includes('session_id=')) {
      setLoading(false);
      return;
    }

    const token = localStorage.getItem('access_token');
    setAuthHeader(token);

    try {
      const { data } = await axios.get('/api/auth/me');
      setUser(data);
    } catch (error) {
      setUser(null);
      storeAccessToken(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  const login = (userData, token) => {
    setUser(userData);
    if (token) {
      storeAccessToken(token);
    }
  };

  const logout = async () => {
    try {
      await axios.post('/api/auth/logout');
    } catch (e) { }
    setUser(null);
    storeAccessToken(null);
  };

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, checkAuth }}>
      {children}
    </AuthContext.Provider>
  );
};

// Protected Route
const ProtectedRoute = ({ children }) => {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="min-h-screen bg-background flex items-center justify-center">
        <Loader2 className="w-12 h-12 animate-spin text-primary" strokeWidth={2.5} />
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  return children;
};

// Landing Page
const LandingPage = () => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [liveStats, setLiveStats] = useState(null);

  useEffect(() => {
    if (user) navigate('/dashboard');
  }, [user, navigate]);

  useEffect(() => {
    let cancelled = false;
    axios
      .get('/api/stats')
      .then(({ data }) => {
        if (!cancelled) setLiveStats(data);
      })
      .catch(() => { });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="min-h-screen bg-background">
      {/* Hero Section */}
      <header className="mx-auto flex max-w-7xl flex-col gap-4 px-4 py-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
        <h1 className="font-heading text-2xl font-black">Rubaru</h1>
        <div className="flex w-full flex-col gap-3 sm:w-auto sm:flex-row sm:gap-4">
          <button
            data-testid="login-nav-btn"
            onClick={() => navigate('/login')}
            className="btn-brutal bg-surface w-full sm:w-auto"
          >
            Login
          </button>
          <button
            data-testid="signup-nav-btn"
            onClick={() => navigate('/signup')}
            className="btn-primary w-full sm:w-auto"
          >
            Sign Up
          </button>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 py-10 sm:px-6 sm:py-12">
        <div className="grid items-center gap-10 lg:grid-cols-2 lg:gap-12">
          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5 }}
          >
            {liveStats && liveStats.online_users > 0 && (
              <span className="mb-5 inline-flex items-center gap-2 rounded-full border-2 border-border bg-surface px-4 py-2 text-sm font-bold shadow-brutal">
                <span className="h-2 w-2 animate-pulse rounded-full bg-green-500" />
                {liveStats.online_users} student{liveStats.online_users === 1 ? '' : 's'} online right now
              </span>
            )}
            <h2 className="mb-6 font-heading text-4xl font-black tracking-tighter sm:text-5xl lg:text-6xl">
              Connect with
              <span className="text-gradient"> College </span>
              Students
            </h2>
            <p className="mb-8 text-base leading-relaxed text-text-secondary sm:text-lg">
              Find study buddies, networking partners, co-founders, or maybe even love.
              Random video chat, screen sharing, and instant skips — with students from
              your college or across India.
            </p>

            <div className="mb-6 flex flex-wrap gap-4 sm:mb-8">
              <button
                data-testid="get-started-btn"
                onClick={() => navigate('/signup')}
                className="btn-primary w-full text-base sm:w-auto sm:text-lg"
              >
                Get Started Free
                <ChevronRight className="inline ml-2" strokeWidth={2.5} />
              </button>
            </div>

            <div className="mb-10 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm font-bold text-text-secondary sm:mb-12">
              <span className="flex items-center gap-1.5">
                <Check className="h-4 w-4 text-green-600" strokeWidth={3} /> College-email verified
              </span>
              <span className="flex items-center gap-1.5">
                <Check className="h-4 w-4 text-green-600" strokeWidth={3} /> No downloads
              </span>
              <span className="flex items-center gap-1.5">
                <Check className="h-4 w-4 text-green-600" strokeWidth={3} /> Works on any WiFi
              </span>
            </div>

            {/* Features */}
            <div className="grid grid-cols-2 gap-3 sm:gap-4">
              {[
                { icon: Building2, text: 'Same College', color: 'bg-accent-mint' },
                { icon: Wifi, text: 'Same Network', color: 'bg-accent-yellow' },
                { icon: Globe, text: 'Cross College', color: 'bg-accent-lilac' },
                { icon: ShieldAlert, text: 'Block & Report', color: 'bg-primary' },
                { icon: ScreenShare, text: 'Screen Share', color: 'bg-accent-yellow' },
                { icon: SkipForward, text: 'Instant Skip', color: 'bg-accent-mint' },
              ].map((feat, i) => (
                <motion.div
                  key={feat.text}
                  initial={{ opacity: 0, y: 20 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.2 + i * 0.1 }}
                  className={`${feat.color} min-h-[110px] border-2 border-border p-3 shadow-brutal sm:min-h-[124px] sm:p-4`}
                >
                  <feat.icon className="w-6 h-6 mb-2" strokeWidth={2.5} />
                  <span className="text-sm font-bold sm:text-base">{feat.text}</span>
                </motion.div>
              ))}
            </div>
          </motion.div>

          <motion.div
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.5, delay: 0.2 }}
            className="hidden lg:block"
          >
            {/* Product mock: what a live call looks like */}
            <div className="card-brutal overflow-hidden p-0">
              <div className="relative h-[500px] bg-gradient-to-br from-[#1c1030] via-[#2a1745] to-[#0f172a] p-5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-3 rounded-[20px] border border-white/20 bg-white/10 px-4 py-2.5 backdrop-blur-xl">
                    <div className="flex h-10 w-10 items-center justify-center rounded-full bg-primary font-heading text-lg font-black text-text-primary">
                      A
                    </div>
                    <div>
                      <p className="font-heading font-bold text-white">Ananya</p>
                      <p className="text-xs text-white/70">IIT Delhi</p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 rounded-full border border-white/20 bg-black/40 px-3 py-1.5 text-xs font-bold text-white backdrop-blur-xl">
                    <span className="h-2 w-2 rounded-full bg-green-400" />
                    Strong
                  </div>
                </div>

                <div className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 text-center">
                  <div className="mx-auto mb-4 flex h-24 w-24 items-center justify-center rounded-full bg-gradient-to-br from-primary to-secondary font-heading text-4xl font-black text-white shadow-brutal">
                    A
                  </div>
                  <p className="font-heading text-lg font-bold text-white/90">Live video call</p>
                </div>

                <div className="absolute right-5 top-24 w-32 overflow-hidden rounded-[18px] border-2 border-white/30 bg-black/60 shadow-brutal">
                  <div className="flex aspect-video items-center justify-center bg-gradient-to-br from-secondary/40 to-primary/40">
                    <span className="font-heading text-2xl font-black text-white">You</span>
                  </div>
                </div>

                <div className="absolute bottom-24 left-5 max-w-[240px] rounded-[18px] rounded-bl-none border border-white/20 bg-white/90 px-4 py-3 text-sm font-medium shadow-brutal">
                  same! which hostel are you in? 😄
                </div>

                <div className="absolute inset-x-5 bottom-5 flex items-center justify-center gap-3">
                  {[
                    { icon: Mic, bg: 'bg-white/15 text-white' },
                    { icon: Video, bg: 'bg-white/15 text-white' },
                    { icon: ScreenShare, bg: 'bg-white/15 text-white' },
                    { icon: MessageSquare, bg: 'bg-white/15 text-white' },
                    { icon: SkipForward, bg: 'bg-secondary text-white' },
                    { icon: PhoneOff, bg: 'bg-red-500 text-white' },
                  ].map((control, index) => (
                    <div
                      key={index}
                      className={`flex h-11 w-11 items-center justify-center rounded-[14px] border border-white/25 backdrop-blur-xl ${control.bg}`}
                    >
                      <control.icon className="h-5 w-5" strokeWidth={2.5} />
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </motion.div>
        </div>

        {/* What You Can Do */}
        <section className="mt-24">
          <h3 className="font-heading text-3xl font-black text-center mb-12">
            What will you find?
          </h3>
          <div className="grid md:grid-cols-4 gap-6">
            {[
              { icon: BookOpen, title: 'Study Buddies', desc: 'Solve problems together', color: 'bg-accent-mint' },
              { icon: Briefcase, title: 'Co-founders', desc: 'Build your startup team', color: 'bg-accent-yellow' },
              { icon: Users, title: 'Networking', desc: 'Grow your circle', color: 'bg-accent-lilac' },
              { icon: Heart, title: 'Love', desc: 'Find your match', color: 'bg-primary' },
            ].map((item, i) => (
              <motion.div
                key={item.title}
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 0.4 + i * 0.1 }}
                className={`${item.color} border-2 border-border p-6 shadow-brutal`}
              >
                <item.icon className="w-10 h-10 mb-4" strokeWidth={2.5} />
                <h4 className="font-heading text-xl font-bold mb-2">{item.title}</h4>
                <p className="text-text-secondary">{item.desc}</p>
              </motion.div>
            ))}
          </div>
        </section>
      </main>
    </div>
  );
};

// Login Page
const LoginPage = ({ initialMode = 'login' }) => {
  const [mode, setMode] = useState(initialMode);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [otp, setOtp] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [loading, setLoading] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const { login } = useAuth();
  const googleOAuthEnabled = isGoogleOAuthEnabled();

  useEffect(() => {
    setMode(initialMode);
    setError('');
    setNotice(location.state?.notice || '');
  }, [initialMode, location.state]);

  const extractApiError = (err, fallback) => {
    const detail = err?.response?.data?.detail;
    if (typeof detail === 'string') {
      return detail;
    }
    if (Array.isArray(detail) && detail[0]?.msg) {
      return detail[0].msg;
    }
    return fallback;
  };

  const openForgotPassword = () => {
    setError('');
    setNotice('');
    setOtp('');
    setNewPassword('');
    setConfirmPassword('');
    setShowNewPassword(false);
    setMode('forgot-email');
  };

  const backToLogin = (successMessage = '') => {
    setError('');
    setPassword('');
    setOtp('');
    setNewPassword('');
    setConfirmPassword('');
    setShowPassword(false);
    setShowNewPassword(false);
    if (location.pathname === '/forgot-password') {
      navigate('/login', {
        replace: true,
        state: successMessage ? { notice: successMessage } : undefined,
      });
    } else {
      setNotice(successMessage);
      setMode('login');
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setNotice('');
    setLoading(true);

    try {
      const { data } = await axios.post(`${API_URL}/api/auth/login`, {
        email: email.trim(),
        password,
      });
      login(data.user, data.access_token);
      navigate('/dashboard');
    } catch (err) {
      setError(extractApiError(err, 'Login failed'));
    } finally {
      setLoading(false);
    }
  };

  const handleSendResetCode = async (e) => {
    if (e) e.preventDefault();
    const cleanedEmail = email.trim();
    if (!cleanedEmail) {
      setError('Enter your college email address.');
      return;
    }
    setError('');
    setNotice('');
    setLoading(true);

    try {
      const { data } = await axios.post(`${API_URL}/api/auth/forgot-password`, {
        email: cleanedEmail,
      });
      setOtp('');
      setNotice(
        data?.message
        || 'If an account exists for this college email, a 6-digit reset code has been sent.'
      );
      setMode('forgot-reset');
    } catch (err) {
      setError(extractApiError(err, 'Failed to send reset code'));
    } finally {
      setLoading(false);
    }
  };

  const handleResetPassword = async (e) => {
    e.preventDefault();
    setError('');

    if (otp.length !== 6) {
      setError('Enter the 6-digit reset code from your college email.');
      return;
    }
    if (newPassword.length < 6) {
      setError('New password must be at least 6 characters.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }

    setLoading(true);
    try {
      const { data } = await axios.post(`${API_URL}/api/auth/reset-password`, {
        email: email.trim(),
        otp,
        new_password: newPassword,
      });
      backToLogin(data?.message || 'Password reset successfully. Sign in with your new password.');
    } catch (err) {
      setError(extractApiError(err, 'Failed to reset password'));
    } finally {
      setLoading(false);
    }
  };

  const handleGoogleLogin = () => {
    // REMINDER: DO NOT HARDCODE THE URL, OR ADD ANY FALLBACKS OR REDIRECT URLS, THIS BREAKS THE AUTH
    const redirectUrl = window.location.origin + '/auth/callback';
    window.location.href = `https://auth.emergentagent.com/?redirect=${encodeURIComponent(redirectUrl)}`;
  };

  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-6">
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        className="w-full max-w-md"
      >
        <div className="card-brutal">
          {mode === 'login' && (
            <>
              <h1 className="font-heading text-3xl font-black mb-2">Welcome Back</h1>
              <p className="text-text-secondary mb-8">Sign in with your college email</p>

              {notice && (
                <div
                  data-testid="login-notice"
                  className="bg-emerald-100 border-2 border-emerald-600 p-4 mb-6 text-emerald-900 font-medium"
                >
                  {notice}
                </div>
              )}

              {error && (
                <div
                  data-testid="login-error"
                  className="bg-red-100 border-2 border-red-500 p-4 mb-6 text-red-700"
                >
                  {error}
                </div>
              )}

              <form onSubmit={handleSubmit} className="space-y-4">
                <div>
                  <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                    College Email
                  </label>
                  <input
                    data-testid="login-email-input"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="input-brutal"
                    placeholder="you@college.ac.in"
                    required
                  />
                </div>

                <div>
                  <div className="flex items-center justify-between mb-2">
                    <label className="text-xs font-bold uppercase tracking-widest block">
                      Password
                    </label>
                    <button
                      type="button"
                      data-testid="forgot-password-link"
                      onClick={openForgotPassword}
                      className="text-xs font-bold text-secondary underline hover:opacity-80"
                    >
                      Forgot password?
                    </button>
                  </div>
                  <div className="relative">
                    <input
                      data-testid="login-password-input"
                      type={showPassword ? 'text' : 'password'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className="input-brutal pr-12"
                      placeholder="••••••••"
                      required
                    />
                    <button
                      type="button"
                      aria-label={showPassword ? 'Hide password' : 'Show password'}
                      onClick={() => setShowPassword((prev) => !prev)}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-text-secondary hover:text-text-primary p-1"
                    >
                      {showPassword ? <EyeOff className="w-5 h-5" /> : <Eye className="w-5 h-5" />}
                    </button>
                  </div>
                </div>

                <button
                  data-testid="login-submit-btn"
                  type="submit"
                  disabled={loading}
                  className="btn-primary w-full flex items-center justify-center"
                >
                  {loading ? <Loader2 className="animate-spin" /> : 'Sign In'}
                </button>
              </form>

              {googleOAuthEnabled && (
                <>
                  <div className="relative my-8">
                    <div className="absolute inset-0 flex items-center">
                      <div className="w-full border-t-2 border-border"></div>
                    </div>
                    <div className="relative flex justify-center">
                      <span className="bg-surface px-4 text-text-secondary">or</span>
                    </div>
                  </div>

                  <button
                    data-testid="google-login-btn"
                    onClick={handleGoogleLogin}
                    className="btn-brutal bg-surface w-full flex items-center justify-center gap-3"
                  >
                    <svg className="w-5 h-5" viewBox="0 0 24 24">
                      <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c.08-1.92 3.28-4.74 3.28-8.09z" />
                      <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
                      <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" />
                      <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" />
                    </svg>
                    Continue with Google
                  </button>
                </>
              )}

              <p className="text-center mt-6 text-text-secondary">
                Don't have an account?{' '}
                <button
                  onClick={() => navigate('/signup')}
                  className="text-secondary font-bold underline"
                >
                  Sign up
                </button>
              </p>
            </>
          )}

          {mode === 'forgot-email' && (
            <>
              <button
                type="button"
                data-testid="back-to-login-btn"
                onClick={() => backToLogin()}
                className="inline-flex items-center gap-2 text-sm font-bold text-text-secondary hover:text-text-primary mb-6"
              >
                <ArrowLeft className="w-4 h-4" />
                Back to Sign In
              </button>

              <h1 className="font-heading text-3xl font-black mb-2">Reset Password</h1>
              <p className="text-text-secondary mb-8">
                Enter your verified college email to receive a 6-digit reset code.
              </p>

              {error && (
                <div
                  data-testid="forgot-error"
                  className="bg-red-100 border-2 border-red-500 p-4 mb-6 text-red-700"
                >
                  {error}
                </div>
              )}

              <form onSubmit={handleSendResetCode} className="space-y-4">
                <div>
                  <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                    College Email
                  </label>
                  <input
                    data-testid="forgot-email-input"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="input-brutal"
                    placeholder="you@college.ac.in"
                    required
                  />
                  <p className="text-sm text-text-secondary mt-2">
                    Only Indian college emails (.ac.in, .edu.in) accepted
                  </p>
                </div>

                <button
                  data-testid="forgot-send-code-btn"
                  type="submit"
                  disabled={loading || !email.trim()}
                  className="btn-primary w-full flex items-center justify-center"
                >
                  {loading ? <Loader2 className="animate-spin" /> : 'Send Reset Code'}
                </button>
              </form>
            </>
          )}

          {mode === 'forgot-reset' && (
            <>
              <button
                type="button"
                data-testid="back-to-login-btn"
                onClick={() => backToLogin()}
                className="inline-flex items-center gap-2 text-sm font-bold text-text-secondary hover:text-text-primary mb-6"
              >
                <ArrowLeft className="w-4 h-4" />
                Back to Sign In
              </button>

              <h1 className="font-heading text-3xl font-black mb-2">Set New Password</h1>
              <p className="text-text-secondary mb-6">
                Enter the 6-digit code sent to <span className="font-semibold text-text-primary">{email.trim()}</span>.
              </p>

              {notice && (
                <div
                  data-testid="reset-notice"
                  className="bg-emerald-100 border-2 border-emerald-600 p-4 mb-6 text-emerald-900"
                >
                  {notice}
                </div>
              )}

              {error && (
                <div
                  data-testid="reset-error"
                  className="bg-red-100 border-2 border-red-500 p-4 mb-6 text-red-700"
                >
                  {error}
                </div>
              )}

              <form onSubmit={handleResetPassword} className="space-y-4">
                <div>
                  <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                    6-Digit Reset Code
                  </label>
                  <input
                    data-testid="reset-otp-input"
                    type="text"
                    inputMode="numeric"
                    value={otp}
                    onChange={(e) => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    className="input-brutal text-center text-2xl tracking-[0.5em]"
                    placeholder="000000"
                    maxLength={6}
                    required
                  />
                </div>

                <div>
                  <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                    New Password
                  </label>
                  <div className="relative">
                    <input
                      data-testid="reset-password-input"
                      type={showNewPassword ? 'text' : 'password'}
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                      className="input-brutal pr-12"
                      placeholder="Min 6 characters"
                      minLength={6}
                      required
                    />
                    <button
                      type="button"
                      aria-label={showNewPassword ? 'Hide password' : 'Show password'}
                      onClick={() => setShowNewPassword((prev) => !prev)}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-text-secondary hover:text-text-primary p-1"
                    >
                      {showNewPassword ? <EyeOff className="w-5 h-5" /> : <Eye className="w-5 h-5" />}
                    </button>
                  </div>
                </div>

                <div>
                  <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                    Confirm New Password
                  </label>
                  <input
                    data-testid="reset-confirm-password-input"
                    type={showNewPassword ? 'text' : 'password'}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    className="input-brutal"
                    placeholder="Re-enter password"
                    minLength={6}
                    required
                  />
                </div>

                <button
                  data-testid="reset-submit-btn"
                  type="submit"
                  disabled={loading || otp.length !== 6 || newPassword.length < 6 || !confirmPassword}
                  className="btn-primary w-full flex items-center justify-center"
                >
                  {loading ? <Loader2 className="animate-spin" /> : 'Reset Password'}
                </button>
              </form>

              <div className="flex items-center justify-between mt-5 text-sm">
                <button
                  type="button"
                  data-testid="resend-reset-code-btn"
                  disabled={loading}
                  onClick={() => handleSendResetCode()}
                  className="text-secondary font-bold underline disabled:opacity-50"
                >
                  Resend code
                </button>
                <button
                  type="button"
                  data-testid="change-reset-email-btn"
                  disabled={loading}
                  onClick={() => {
                    setError('');
                    setNotice('');
                    setOtp('');
                    setMode('forgot-email');
                  }}
                  className="text-text-secondary underline disabled:opacity-50"
                >
                  Change email
                </button>
              </div>
            </>
          )}
        </div>
      </motion.div>
    </div>
  );
};

// Signup Page
const SignupPage = () => {
  const [step, setStep] = useState(1);
  const [email, setEmail] = useState('');
  const [otp, setOtp] = useState('');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [interests, setInterests] = useState([]);
  const [lookingFor, setLookingFor] = useState([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const navigate = useNavigate();
  const { login } = useAuth();

  const interestOptions = ['Coding', 'Design', 'Business', 'Music', 'Sports', 'Art', 'Gaming', 'Reading', 'Travel', 'Fitness'];
  const lookingForOptions = [
    { id: 'study_buddy', label: 'Study Buddy', icon: BookOpen },
    { id: 'networking', label: 'Networking', icon: Users },
    { id: 'cofounder', label: 'Co-founder', icon: Briefcase },
    { id: 'love', label: 'Love', icon: Heart },
  ];

  const sendOtp = async () => {
    setError('');
    setLoading(true);
    try {
      await axios.post(`${API_URL}/api/auth/send-otp`, { email });
      setStep(2);
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to send OTP');
    } finally {
      setLoading(false);
    }
  };

  const verifyOtp = async () => {
    setError('');
    setLoading(true);
    try {
      await axios.post(`${API_URL}/api/auth/verify-otp`, { email, otp });
      setStep(3);
    } catch (err) {
      setError(err.response?.data?.detail || 'Invalid OTP');
    } finally {
      setLoading(false);
    }
  };

  const handleRegister = async () => {
    setError('');
    setLoading(true);
    try {
      const { data } = await axios.post(`${API_URL}/api/auth/register`, {
        email,
        password,
        name,
        interests,
        looking_for: lookingFor,
      });
      login(data.user, data.access_token);
      navigate('/dashboard');
    } catch (err) {
      setError(err.response?.data?.detail || 'Registration failed');
    } finally {
      setLoading(false);
    }
  };

  const toggleInterest = (interest) => {
    setInterests(prev =>
      prev.includes(interest) ? prev.filter(i => i !== interest) : [...prev, interest]
    );
  };

  const toggleLookingFor = (item) => {
    setLookingFor(prev =>
      prev.includes(item) ? prev.filter(i => i !== item) : [...prev, item]
    );
  };

  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-6">
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        className="w-full max-w-md"
      >
        <div className="card-brutal">
          {/* Progress */}
          <div className="flex gap-2 mb-8">
            {[1, 2, 3, 4].map((s) => (
              <div
                key={s}
                className={`h-2 flex-1 border-2 border-border ${s <= step ? 'bg-primary' : 'bg-surface'}`}
              />
            ))}
          </div>

          {error && (
            <div className="bg-red-100 border-2 border-red-500 p-4 mb-6 text-red-700">
              {error}
            </div>
          )}

          <AnimatePresence mode="wait">
            {step === 1 && (
              <motion.div
                key="step1"
                initial={{ opacity: 0, x: 20 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -20 }}
              >
                <h1 className="font-heading text-3xl font-black mb-2">Join Rubaru</h1>
                <p className="text-text-secondary mb-8">Enter your college email to get started</p>

                <div className="mb-6">
                  <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                    College Email
                  </label>
                  <input
                    data-testid="signup-email-input"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="input-brutal"
                    placeholder="you@college.ac.in"
                  />
                  <p className="text-sm text-text-secondary mt-2">
                    Only Indian college emails (.ac.in, .edu.in) accepted
                  </p>
                </div>

                <button
                  data-testid="send-otp-btn"
                  onClick={sendOtp}
                  disabled={loading || !email}
                  className="btn-primary w-full flex items-center justify-center"
                >
                  {loading ? <Loader2 className="animate-spin" /> : 'Send OTP'}
                </button>
              </motion.div>
            )}

            {step === 2 && (
              <motion.div
                key="step2"
                initial={{ opacity: 0, x: 20 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -20 }}
              >
                <h1 className="font-heading text-3xl font-black mb-2">Verify Email</h1>
                <p className="text-text-secondary mb-8">Enter the 6-digit code sent to {email}</p>

                <div className="mb-6">
                  <input
                    data-testid="otp-input"
                    type="text"
                    value={otp}
                    onChange={(e) => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    className="input-brutal text-center text-2xl tracking-[0.5em]"
                    placeholder="000000"
                    maxLength={6}
                  />
                </div>

                <button
                  data-testid="verify-otp-btn"
                  onClick={verifyOtp}
                  disabled={loading || otp.length !== 6}
                  className="btn-primary w-full flex items-center justify-center"
                >
                  {loading ? <Loader2 className="animate-spin" /> : 'Verify'}
                </button>

                <button
                  onClick={() => { setStep(1); setOtp(''); }}
                  className="w-full mt-4 text-text-secondary"
                >
                  Change email
                </button>
              </motion.div>
            )}

            {step === 3 && (
              <motion.div
                key="step3"
                initial={{ opacity: 0, x: 20 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -20 }}
              >
                <h1 className="font-heading text-3xl font-black mb-2">Create Account</h1>
                <p className="text-text-secondary mb-8">Set up your profile</p>

                <div className="space-y-4 mb-6">
                  <div>
                    <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                      Your Name
                    </label>
                    <input
                      data-testid="signup-name-input"
                      type="text"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      className="input-brutal"
                      placeholder="Your name"
                    />
                  </div>

                  <div>
                    <label className="text-xs font-bold uppercase tracking-widest mb-2 block">
                      Password
                    </label>
                    <input
                      data-testid="signup-password-input"
                      type="password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className="input-brutal"
                      placeholder="Min 6 characters"
                    />
                  </div>
                </div>

                <button
                  data-testid="continue-interests-btn"
                  onClick={() => setStep(4)}
                  disabled={!name || password.length < 6}
                  className="btn-primary w-full"
                >
                  Continue
                </button>
              </motion.div>
            )}

            {step === 4 && (
              <motion.div
                key="step4"
                initial={{ opacity: 0, x: 20 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -20 }}
              >
                <h1 className="font-heading text-3xl font-black mb-2">What are you looking for?</h1>
                <p className="text-text-secondary mb-6">Select all that apply</p>

                <div className="grid grid-cols-2 gap-3 mb-6">
                  {lookingForOptions.map((opt) => (
                    <button
                      key={opt.id}
                      data-testid={`looking-for-${opt.id}`}
                      onClick={() => toggleLookingFor(opt.id)}
                      className={`p-4 border-2 border-border flex flex-col items-center gap-2 transition-all
                        ${lookingFor.includes(opt.id) ? 'bg-primary shadow-brutal' : 'bg-surface hover:shadow-brutal'}`}
                    >
                      <opt.icon strokeWidth={2.5} className="w-6 h-6" />
                      <span className="font-bold text-sm">{opt.label}</span>
                    </button>
                  ))}
                </div>

                <div className="mb-6">
                  <label className="text-xs font-bold uppercase tracking-widest mb-3 block">
                    Your Interests
                  </label>
                  <div className="flex flex-wrap gap-2">
                    {interestOptions.map((interest) => (
                      <button
                        key={interest}
                        data-testid={`interest-${interest.toLowerCase()}`}
                        onClick={() => toggleInterest(interest)}
                        className={`px-4 py-2 border-2 border-border text-sm font-bold transition-all
                          ${interests.includes(interest) ? 'bg-secondary text-white shadow-brutal' : 'bg-surface'}`}
                      >
                        {interest}
                      </button>
                    ))}
                  </div>
                </div>

                <button
                  data-testid="complete-signup-btn"
                  onClick={handleRegister}
                  disabled={loading || lookingFor.length === 0}
                  className="btn-primary w-full flex items-center justify-center"
                >
                  {loading ? <Loader2 className="animate-spin" /> : 'Complete Signup'}
                </button>
              </motion.div>
            )}
          </AnimatePresence>

          <p className="text-center mt-6 text-text-secondary">
            Already have an account?{' '}
            <button
              onClick={() => navigate('/login')}
              className="text-secondary font-bold underline"
            >
              Sign in
            </button>
          </p>
        </div>
      </motion.div>
    </div>
  );
};

// Auth Callback for Google OAuth
const AuthCallback = () => {
  const navigate = useNavigate();
  const { login } = useAuth();
  const hasProcessed = useRef(false);

  useEffect(() => {
    if (hasProcessed.current) return;
    hasProcessed.current = true;

    const processCallback = async () => {
      const hash = window.location.hash;
      const sessionIdMatch = hash.match(/session_id=([^&]+)/);

      if (!sessionIdMatch) {
        navigate('/login');
        return;
      }

      const sessionId = sessionIdMatch[1];

      try {
        const { data } = await axios.post(`${API_URL}/api/auth/google/callback`, {
          session_id: sessionId
        });
        login(data.user, data.access_token);
        navigate('/dashboard');
      } catch (err) {
        console.error('Auth callback error:', err);
        navigate('/login');
      }
    };

    processCallback();
  }, [navigate, login]);

  return (
    <div className="min-h-screen bg-background flex items-center justify-center">
      <Loader2 className="w-12 h-12 animate-spin text-primary" strokeWidth={2.5} />
    </div>
  );
};

// Dashboard
const Dashboard = () => {
  const { user, logout } = useAuth();
  const [activeTab, setActiveTab] = useState('connect');
  const [stats, setStats] = useState({ online_users: 0, total_calls: 0 });
  const [realtimeReady, setRealtimeReady] = useState(false);
  const [dashboardNotice, setDashboardNotice] = useState('');
  const [incomingFriendCall, setIncomingFriendCall] = useState(null);
  const [outgoingFriendCall, setOutgoingFriendCall] = useState(null);
  const [friendCallSession, setFriendCallSession] = useState(null);
  const appSocketRef = useRef(null);
  const outgoingFriendCallRef = useRef(null);

  const fetchStats = useCallback(async () => {
    try {
      const { data } = await axios.get(`${API_URL}/api/stats`);
      setStats(data);
    } catch (e) { }
  }, []);

  useEffect(() => {
    fetchStats();
    const interval = setInterval(fetchStats, 30000);
    return () => clearInterval(interval);
  }, [fetchStats]);

  // Refresh the online count once this user's socket is registered, so the
  // header does not show a count taken before the user came online.
  useEffect(() => {
    if (realtimeReady) {
      fetchStats();
    }
  }, [realtimeReady, fetchStats]);

  useEffect(() => {
    outgoingFriendCallRef.current = outgoingFriendCall;
  }, [outgoingFriendCall]);

  useEffect(() => {
    if (!user) {
      return undefined;
    }

    const socket = io(SOCKET_URL, {
      transports: ['websocket'],
      withCredentials: true,
      reconnection: true,
      reconnectionAttempts: 8,
      reconnectionDelay: 1000,
    });
    appSocketRef.current = socket;

    const registerSocketUser = async () => {
      const accessToken = await getFreshAccessToken();
      if (!accessToken) {
        setDashboardNotice('Your session expired. Please sign in again.');
        return;
      }

      socket.emit('register_user', {
        user_id: user.user_id,
        access_token: accessToken,
      });
    };

    socket.on('connect', registerSocketUser);
    socket.on('registered', () => {
      setRealtimeReady(true);
    });
    socket.on('disconnect', () => {
      setRealtimeReady(false);
    });
    socket.on('error', (data) => {
      if (data?.detail) {
        setDashboardNotice(data.detail);
      }
    });
    // The server pushes match_found to a waiting user as soon as someone
    // pairs with them; ConnectTab then polls at once instead of waiting.
    socket.on('match_found', (data) => {
      window.dispatchEvent(new CustomEvent(MATCH_FOUND_EVENT, { detail: data }));
    });
    socket.on('friend_call_invite', (data) => {
      setIncomingFriendCall(data);
      setActiveTab('friends');
      setDashboardNotice(`${data?.caller?.name || 'A friend'} is calling you.`);
    });
    socket.on('friend_call_invite_sent', (data) => {
      if (outgoingFriendCallRef.current?.callId === data?.call_id) {
        setOutgoingFriendCall((previous) => previous ? { ...previous, status: 'ringing' } : previous);
      }
    });
    socket.on('friend_call_accepted', (data) => {
      const acceptedFriend = data?.callee || outgoingFriendCallRef.current?.friend;
      if (!acceptedFriend) {
        return;
      }
      setFriendCallSession({
        matchedUser: acceptedFriend,
        callId: data.call_id,
        mode: 'friend',
        isInitiator: true,
      });
      setOutgoingFriendCall(null);
      setIncomingFriendCall(null);
      setDashboardNotice('');
    });
    socket.on('friend_call_declined', (data) => {
      if (outgoingFriendCallRef.current?.callId === data?.call_id) {
        setOutgoingFriendCall(null);
        setDashboardNotice('Friend call declined.');
      }
    });

    if (socket.connected) {
      void registerSocketUser();
    }

    return () => {
      socket.disconnect();
      appSocketRef.current = null;
      setRealtimeReady(false);
    };
  }, [user]);

  const startFriendCall = (friend) => {
    if (!appSocketRef.current || !realtimeReady) {
      setDashboardNotice('Realtime connection is not ready yet. Please wait a moment and try again.');
      return;
    }

    const callId = `call_${Math.random().toString(16).slice(2, 14)}`;
    setOutgoingFriendCall({ friend, callId, status: 'dialing' });
    setDashboardNotice(`Calling ${friend.name}...`);
    appSocketRef.current.emit('friend_call_invite', {
      target_id: friend.user_id,
      call_id: callId,
    });
  };

  const acceptFriendCall = () => {
    if (!incomingFriendCall || !appSocketRef.current) {
      return;
    }

    appSocketRef.current.emit('friend_call_accept', {
      target_id: incomingFriendCall.from_id,
      call_id: incomingFriendCall.call_id,
    });
    setFriendCallSession({
      matchedUser: incomingFriendCall.caller,
      callId: incomingFriendCall.call_id,
      mode: 'friend',
      isInitiator: false,
    });
    setIncomingFriendCall(null);
    setOutgoingFriendCall(null);
    setDashboardNotice('');
  };

  const declineFriendCall = () => {
    if (!incomingFriendCall || !appSocketRef.current) {
      return;
    }

    appSocketRef.current.emit('friend_call_decline', {
      target_id: incomingFriendCall.from_id,
      call_id: incomingFriendCall.call_id,
    });
    setDashboardNotice('Friend call declined.');
    setIncomingFriendCall(null);
  };

  const endFriendCall = () => {
    setFriendCallSession(null);
  };

  const tabs = [
    { id: 'connect', label: 'Connect', icon: Video },
    { id: 'friends', label: 'Friends', icon: Users },
    { id: 'history', label: 'History', icon: History },
    { id: 'profile', label: 'Profile', icon: Settings },
  ];

  if (friendCallSession) {
    return (
      <div className="min-h-screen bg-background">
        <header className="bg-surface border-b-2 border-border p-4">
          <div className="max-w-7xl mx-auto flex items-center justify-between">
            <h1 className="font-heading text-2xl font-black">Rubaru</h1>
            <span className="font-bold text-sm text-text-secondary">Friend call in progress</span>
          </div>
        </header>
        <div className="max-w-7xl mx-auto p-6">
          <VideoCall
            matchedUser={friendCallSession.matchedUser}
            callId={friendCallSession.callId}
            mode={friendCallSession.mode}
            isInitiator={friendCallSession.isInitiator}
            onEndCall={endFriendCall}
          />
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background">
      {/* Header */}
      <header className="sticky top-0 z-40 border-b-2 border-border bg-surface/85 px-4 py-4 backdrop-blur-xl sm:px-6">
        <div className="max-w-7xl mx-auto flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <h1 className="font-heading text-xl font-black sm:text-2xl">Rubaru</h1>

          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between md:justify-end md:gap-6">
            <div className="hidden md:flex items-center gap-4 text-sm">
              <span className="flex items-center gap-2">
                <span className="w-2 h-2 bg-green-500 rounded-full animate-pulse"></span>
                {stats.online_users} online
              </span>
              <span>{stats.total_calls} calls made</span>
            </div>

            <div className="flex items-center justify-between gap-3">
              <span className="max-w-[12rem] truncate font-bold sm:max-w-none">{user?.name}</span>
              <button
                data-testid="logout-btn"
                onClick={logout}
                className="btn-brutal bg-surface !min-w-[52px] !px-3 !py-3"
                aria-label="Logout"
              >
                <LogOut className="w-5 h-5" strokeWidth={2.5} />
              </button>
            </div>
          </div>
        </div>
      </header>

      <div className="max-w-7xl mx-auto p-6">
        {dashboardNotice && (
          <div className="mb-6 border-2 border-border bg-accent-yellow px-4 py-3 shadow-brutal">
            <p className="font-bold">{dashboardNotice}</p>
          </div>
        )}

        {incomingFriendCall && (
          <div className="mb-6 border-2 border-border bg-surface px-5 py-5 shadow-brutal">
            <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
              <div>
                <p className="text-xs font-bold uppercase tracking-widest text-text-secondary">Incoming Friend Call</p>
                <h2 className="font-heading text-2xl font-black">{incomingFriendCall.caller?.name} is calling</h2>
                <p className="text-text-secondary">{incomingFriendCall.caller?.college}</p>
              </div>
              <div className="flex w-full flex-col gap-3 sm:w-auto sm:flex-row">
                <button onClick={acceptFriendCall} className="btn-primary w-full sm:w-auto">
                  Accept Call
                </button>
                <button onClick={declineFriendCall} className="btn-brutal bg-surface w-full sm:w-auto">
                  Decline
                </button>
              </div>
            </div>
          </div>
        )}

        {outgoingFriendCall && (
          <div className="mb-6 border-2 border-border bg-accent-lilac px-4 py-3 shadow-brutal">
            <p className="font-bold">
              Calling {outgoingFriendCall.friend.name}...
              <span className="ml-2 text-sm text-text-secondary">
                {outgoingFriendCall.status === 'ringing' ? 'Waiting for them to accept.' : 'Sending invite.'}
              </span>
            </p>
          </div>
        )}

        {/* Tabs */}
        <div className="-mx-1 mb-8 flex gap-2 overflow-x-auto px-1 pb-2">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              data-testid={`tab-${tab.id}`}
              onClick={() => setActiveTab(tab.id)}
              className={`flex min-h-[52px] shrink-0 items-center gap-2 whitespace-nowrap border-2 border-border px-4 py-3 text-sm font-bold transition-all sm:px-6 sm:text-base
                ${activeTab === tab.id ? 'bg-primary shadow-brutal' : 'bg-surface hover:shadow-brutal'}`}
            >
              <tab.icon className="w-5 h-5" strokeWidth={2.5} />
              {tab.label}
            </button>
          ))}
        </div>

        {/* Tab Content */}
        <AnimatePresence mode="wait">
          {activeTab === 'connect' && <ConnectTab key="connect" />}
          {activeTab === 'friends' && (
            <FriendsTab
              key="friends"
              onStartFriendCall={startFriendCall}
              realtimeReady={realtimeReady}
              outgoingFriendCall={outgoingFriendCall}
            />
          )}
          {activeTab === 'history' && <HistoryTab key="history" />}
          {activeTab === 'profile' && <ProfileTab key="profile" />}
        </AnimatePresence>
      </div>
    </div>
  );
};

// Network Test — verifies STUN + TURN from this exact device/network and
// cross-checks TURN credentials from the backend's network.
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

// Connect Tab
// Single-choice purpose picker (an ARIA radio group: Tab reaches the chosen
// option, arrow keys move the choice).
const PurposePicker = ({ value, onChange }) => {
  const optionRefs = useRef([]);

  const handleKeyDown = (event, index) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) {
      return;
    }
    event.preventDefault();
    const nextIndex = (index + step + MATCH_PURPOSES.length) % MATCH_PURPOSES.length;
    onChange(MATCH_PURPOSES[nextIndex].id);
    optionRefs.current[nextIndex]?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-labelledby="purpose-heading"
      className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4"
    >
      {MATCH_PURPOSES.map((option, index) => {
        const selected = option.id === value;
        return (
          <button
            key={option.id}
            ref={(element) => { optionRefs.current[index] = element; }}
            type="button"
            role="radio"
            aria-checked={selected}
            tabIndex={selected ? 0 : -1}
            data-testid={`purpose-${option.id}`}
            onClick={() => onChange(option.id)}
            onKeyDown={(event) => handleKeyDown(event, index)}
            className={`relative flex min-h-[128px] w-full flex-col items-start gap-2 border-2 border-border p-4 text-left transition-all sm:p-5
              ${selected ? 'bg-primary shadow-brutal' : 'bg-surface hover:-translate-y-0.5 hover:shadow-brutal'}`}
          >
            {selected && (
              <span className="absolute right-3 top-3 flex h-6 w-6 items-center justify-center rounded-full border-2 border-border bg-surface">
                <Check className="h-3.5 w-3.5" strokeWidth={3} />
              </span>
            )}
            <option.icon className="h-7 w-7" strokeWidth={2.5} />
            <span className="pr-6 font-heading text-base font-bold leading-tight sm:text-lg">{option.label}</span>
            <span className={`text-xs leading-snug sm:text-sm ${selected ? 'text-text-primary' : 'text-text-secondary'}`}>
              {option.desc}
            </span>
          </button>
        );
      })}
    </div>
  );
};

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

  // Omegle-style skip: drop the current call and requeue instantly in the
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

// Video Call Component
const VideoCall = ({ matchedUser, callId, mode, purpose, isInitiator, onEndCall, onSkip }) => {
  const { user } = useAuth();
  // Friend calls skip the matcher, so they carry no purpose.
  const purposeInfo = mode === 'friend' ? null : getMatchPurpose(purpose);
  const purposeId = purposeInfo?.id;
  const [isMuted, setIsMuted] = useState(false);
  const [isVideoOff, setIsVideoOff] = useState(false);
  const [isScreenSharing, setIsScreenSharing] = useState(false);
  const [remoteScreenSharing, setRemoteScreenSharing] = useState(false);
  const [connectionQuality, setConnectionQuality] = useState(null);
  const [forceRelay, setForceRelay] = useState(false);
  const [chatOpen, setChatOpen] = useState(() => typeof window !== 'undefined' && window.innerWidth >= 1024);
  const [messages, setMessages] = useState([]);
  const [newMessage, setNewMessage] = useState('');
  const [iceBreakers, setIceBreakers] = useState([]);
  const [callError, setCallError] = useState('');
  const [actionFeedback, setActionFeedback] = useState('');
  const [reportOpen, setReportOpen] = useState(false);
  const [reportReason, setReportReason] = useState('harassment');
  const [reportDetails, setReportDetails] = useState('');
  const [actionLoading, setActionLoading] = useState('');
  const [callStatus, setCallStatus] = useState('Preparing secure call...');
  const [remoteVideoReady, setRemoteVideoReady] = useState(false);
  const [unreadMessages, setUnreadMessages] = useState(0);
  const [providerOverride, setProviderOverride] = useState(null);
  const localVideoRef = useRef(null);
  const remoteVideoRef = useRef(null);
  const chatOpenRef = useRef(chatOpen);
  const remoteVideoReadyRef = useRef(false);
  const fallbackTimeoutRef = useRef(null);
  const remoteStreamRef = useRef(null);
  const peerConnectionRef = useRef(null);
  const socketRef = useRef(null);
  const localStreamRef = useRef(null);
  const dailyCallRef = useRef(null);
  const callProviderRef = useRef('webrtc');
  const pendingIceCandidatesRef = useRef([]);
  const messagesEndRef = useRef(null);
  const remoteReadyRef = useRef(false);
  const offerStartedRef = useRef(false);
  const socketRegisteredRef = useRef(false);
  const screenStreamRef = useRef(null);
  const videoSenderRef = useRef(null);
  const statsIntervalRef = useRef(null);
  const statsPrevRef = useRef({ lost: 0, received: 0 });
  const iceRestartAttemptedRef = useRef(false);
  const skipLockRef = useRef(false);
  const onSkipRef = useRef(onSkip);
  const canScreenShare = typeof navigator !== 'undefined' && Boolean(navigator.mediaDevices?.getDisplayMedia);

  useEffect(() => {
    onSkipRef.current = onSkip;
  }, [onSkip]);
  const reportReasonOptions = [
    { id: 'harassment', label: 'Harassment' },
    { id: 'hate', label: 'Hate speech' },
    { id: 'spam', label: 'Spam' },
    { id: 'sexual_content', label: 'Sexual content' },
    { id: 'violence', label: 'Violence' },
    { id: 'impersonation', label: 'Impersonation' },
    { id: 'other', label: 'Other' },
  ];

  const handleEndCall = useCallback((notifyPeer = true) => {
    if (notifyPeer && socketRef.current) {
      socketRef.current.emit('end_call', {
        target_id: matchedUser.user_id,
        call_id: callId
      });
    }
    onEndCall();
  }, [callId, matchedUser.user_id, onEndCall]);

  const debugLog = useCallback((stage, details = {}) => {
    const payload = {
      timestamp: new Date().toISOString(),
      callId,
      stage,
      provider: callProviderRef.current,
      details,
    };
    console.log(`[RubaruCall ${callId}] ${stage}`, payload);
    if (typeof window !== 'undefined') {
      window.__rubaruCallDebug = payload;
      if (!Array.isArray(window.__rubaruCallLog)) {
        window.__rubaruCallLog = [];
      }
      window.__rubaruCallLog.push(payload);
    }
  }, [callId]);

  // Fetch ice breakers
  useEffect(() => {
    const fetchIceBreakers = async () => {
      try {
        const requestBody = { other_user_id: matchedUser.user_id };
        if (purposeId) {
          requestBody.purpose = purposeId;
        }
        const { data } = await axios.post('/api/ai/ice-breaker', requestBody);
        if (typeof data.ice_breakers === 'string') {
          setIceBreakers(data.ice_breakers.split('\n').filter(s => s.trim()));
        } else {
          setIceBreakers(data.ice_breakers || []);
        }
      } catch (e) { }
    };
    fetchIceBreakers();
  }, [matchedUser, purposeId]);

  useEffect(() => {
    if (!chatOpen) {
      return;
    }
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, chatOpen]);

  useEffect(() => {
    if (chatOpen && unreadMessages > 0) {
      setUnreadMessages(0);
    }
  }, [chatOpen, unreadMessages]);

  useEffect(() => {
    if (!actionFeedback) {
      return undefined;
    }
    const timerId = setTimeout(() => setActionFeedback(''), 4000);
    return () => clearTimeout(timerId);
  }, [actionFeedback]);

  useEffect(() => {
    chatOpenRef.current = chatOpen;
  }, [chatOpen]);

  useEffect(() => {
    remoteVideoReadyRef.current = remoteVideoReady;
  }, [remoteVideoReady]);

  useEffect(() => {
    remoteVideoReadyRef.current = false;
    iceRestartAttemptedRef.current = false;
    skipLockRef.current = false;
    statsPrevRef.current = { lost: 0, received: 0 };
    setProviderOverride(null);
    setForceRelay(false);
    setIsScreenSharing(false);
    setRemoteScreenSharing(false);
    setConnectionQuality(null);
    if (fallbackTimeoutRef.current) {
      window.clearTimeout(fallbackTimeoutRef.current);
      fallbackTimeoutRef.current = null;
    }
  }, [callId]);

  const attachVideoElementStream = useCallback((videoElement, stream, { muted = false } = {}) => {
    if (!videoElement) {
      return;
    }
    videoElement.muted = muted;
    videoElement.srcObject = stream || null;
    if (stream) {
      ensureVideoPlayback(videoElement);
    }
  }, []);

  const buildMediaStreamFromTracks = useCallback((tracks) => {
    const stream = new MediaStream();
    tracks.forEach((track) => {
      if (track && !stream.getTracks().some((existingTrack) => existingTrack.id === track.id)) {
        stream.addTrack(track);
      }
    });
    return stream.getTracks().length > 0 ? stream : null;
  }, []);

  const syncDailyParticipantMedia = useCallback(() => {
    const callObject = dailyCallRef.current;
    if (!callObject?.participants) {
      return;
    }

    const participants = callObject.participants();
    const localParticipant = participants.local;
    const remoteParticipant = Object.values(participants).find((participant) => participant && !participant.local);
    debugLog('daily:participants-sync', {
      local: summarizeDailyParticipant(localParticipant),
      remote: summarizeDailyParticipant(remoteParticipant),
    });

    const localStream = buildMediaStreamFromTracks([
      localParticipant?.tracks?.video?.persistentTrack || localParticipant?.tracks?.video?.track || null,
    ]);
    localStreamRef.current = localStream;
    attachVideoElementStream(localVideoRef.current, localStream, { muted: true });

    const remoteScreenTrack =
      remoteParticipant?.tracks?.screenVideo?.persistentTrack || remoteParticipant?.tracks?.screenVideo?.track || null;
    const remoteCameraTrack =
      remoteParticipant?.tracks?.video?.persistentTrack || remoteParticipant?.tracks?.video?.track || null;
    setRemoteScreenSharing(Boolean(remoteScreenTrack));
    const remoteStream = buildMediaStreamFromTracks([
      remoteScreenTrack || remoteCameraTrack,
      remoteParticipant?.tracks?.audio?.persistentTrack || remoteParticipant?.tracks?.audio?.track || null,
    ]);
    remoteStreamRef.current = remoteStream;
    attachVideoElementStream(remoteVideoRef.current, remoteStream, { muted: false });

    const hasRemoteVideo = Boolean(remoteScreenTrack || remoteCameraTrack);
    setRemoteVideoReady(hasRemoteVideo);
    if (hasRemoteVideo) {
      setCallStatus('Connected');
      return;
    }
    if (remoteParticipant) {
      setCallStatus('Waiting for their camera...');
      return;
    }
    setCallStatus('Waiting for the other person to join...');
  }, [attachVideoElementStream, buildMediaStreamFromTracks, debugLog]);

  useEffect(() => {
    let isMounted = true;
    const remoteVideoElement = remoteVideoRef.current;
    const localVideoElement = localVideoRef.current;

    const setupCall = async () => {
      try {
        debugLog('setup:start', {
          matchedUserId: matchedUser.user_id,
          matchedUserName: matchedUser.name,
          mode,
          isInitiator,
          providerOverride,
        });
        remoteReadyRef.current = false;
        offerStartedRef.current = false;
        socketRegisteredRef.current = false;
        iceRestartAttemptedRef.current = false;
        statsPrevRef.current = { lost: 0, received: 0 };
        callProviderRef.current = 'webrtc';
        setCallStatus('Connecting to live call...');
        setRemoteVideoReady(false);
        remoteVideoReadyRef.current = false;
        setCallError('');
        pendingIceCandidatesRef.current = [];
        if (fallbackTimeoutRef.current) {
          window.clearTimeout(fallbackTimeoutRef.current);
          fallbackTimeoutRef.current = null;
        }
        remoteStreamRef.current = null;
        attachVideoElementStream(remoteVideoRef.current, null);

        const callSessionPromise = axios.get(`/api/calls/session/${callId}`, {
          params: providerOverride ? { provider: providerOverride } : undefined,
        }).then(({ data }) => {
          debugLog('session:received', {
            provider: data.provider,
            requested_provider: providerOverride,
            mode: data.mode,
            daily_enabled: data.daily_enabled,
            room_url: data.room_url,
            token_present: Boolean(data.token),
            turn_enabled: data.turn_enabled,
            turn_required: data.turn_required,
            ice_server_count: Array.isArray(data.ice_servers) ? data.ice_servers.length : 0,
          });
          return data;
        }).catch((error) => {
          debugLog('session:error', {
            status: error?.response?.status,
            detail: error?.response?.data,
            message: getErrorMessage(error, 'Call session request failed.'),
          });
          throw error;
        });

        socketRef.current = io(SOCKET_URL, {
          transports: ['websocket'],
          withCredentials: true,
          reconnection: true,
          reconnectionAttempts: 8,
          reconnectionDelay: 1000,
        });

        const waitForSocketRegistration = () =>
          new Promise((resolve, reject) => {
            const timeoutId = window.setTimeout(() => {
              cleanup();
              reject(new Error('Socket registration timed out.'));
            }, 10000);

            const cleanup = () => {
              window.clearTimeout(timeoutId);
              socketRef.current?.off('registered', handleRegistered);
              socketRef.current?.off('error', handleSocketError);
              socketRef.current?.off('disconnect', handleDisconnect);
            };

            const handleRegistered = () => {
              socketRegisteredRef.current = true;
              debugLog('socket:registered', { socketId: socketRef.current?.id });
              cleanup();
              resolve();
            };

            const handleSocketError = (data) => {
              const detail = data?.detail || 'Socket registration failed.';
              debugLog('socket:registration-error', data || {});
              cleanup();
              reject(new Error(detail));
            };

            const handleDisconnect = () => {
              debugLog('socket:registration-disconnect', { socketId: socketRef.current?.id });
              cleanup();
              reject(new Error('Socket disconnected before registration completed.'));
            };

            socketRef.current.on('registered', handleRegistered);
            socketRef.current.on('error', handleSocketError);
            socketRef.current.on('disconnect', handleDisconnect);
          });

        const registerSocketUser = async () => {
          const accessToken = await getFreshAccessToken();
          if (!accessToken) {
            setCallError('Your session expired. Please log in again before starting a call.');
            debugLog('socket:register-missing-token');
            return;
          }

          debugLog('socket:register-user', {
            userId: user.user_id,
            socketId: socketRef.current?.id,
          });
          if (!socketRef.current) {
            return;
          }
          socketRef.current.emit('register_user', {
            user_id: user.user_id,
            access_token: accessToken,
          });
        };

        socketRef.current.on('connect', () => {
          debugLog('socket:connect', { socketId: socketRef.current?.id });
          void registerSocketUser();
        });
        socketRef.current.on('disconnect', (reason) => {
          debugLog('socket:disconnect', { reason, socketId: socketRef.current?.id });
        });
        socketRef.current.on('chat_message', (data) => {
          debugLog('socket:chat-message', { from_id: data?.from_id, hasMessage: Boolean(data?.message) });
          setMessages(prev => [...prev, { from: 'them', text: data.message }]);
          if (!chatOpenRef.current) {
            setUnreadMessages(prev => prev + 1);
          }
        });
        socketRef.current.on('error', (data) => {
          debugLog('socket:error', data || {});
          const detail = data?.detail || '';
          // Rate-limit nudges are not call failures — show them gently.
          if (/too many/i.test(detail)) {
            setActionFeedback(detail);
            return;
          }
          setCallError(detail || 'A realtime error interrupted the call.');
        });
        socketRef.current.on('screen_share', (data) => {
          if (data?.from_id !== matchedUser.user_id || data?.call_id !== callId) {
            return;
          }
          debugLog('socket:screen-share', data || {});
          if (callProviderRef.current !== 'daily') {
            setRemoteScreenSharing(Boolean(data?.active));
          }
        });
        socketRef.current.on('call_ended', (data) => {
          if (data?.from_id !== matchedUser.user_id || data?.call_id !== callId) {
            return;
          }
          debugLog('socket:call-ended', data || {});
          if (onSkipRef.current && !skipLockRef.current) {
            skipLockRef.current = true;
            onSkipRef.current('peer_left');
            return;
          }
          handleEndCall(false);
        });

        if (socketRef.current.connected) {
          void registerSocketUser();
        }

        const [callSession] = await Promise.all([callSessionPromise, waitForSocketRegistration()]);
        if (!isMounted) {
          return;
        }

        const callMode = callSession.mode || mode;
        const canFallbackToDaily = Boolean(callSession.daily_enabled) && ['same_college', 'same_wifi'].includes(callMode);
        let fallbackTriggered = false;
        const triggerDailyFallback = (reason, details = {}) => {
          if (!isMounted || providerOverride === 'daily' || fallbackTriggered || !canFallbackToDaily) {
            return false;
          }
          fallbackTriggered = true;
          if (fallbackTimeoutRef.current) {
            window.clearTimeout(fallbackTimeoutRef.current);
            fallbackTimeoutRef.current = null;
          }
          debugLog('fallback:daily-requested', {
            reason,
            mode: callMode,
            ...details,
          });
          setCallError('');
          setCallStatus('Trying Daily relay...');
          setProviderOverride('daily');
          return true;
        };

        if (callSession.provider === 'daily') {
          callProviderRef.current = 'daily';
          debugLog('daily:init', {
            room_url: callSession.room_url,
            token_present: Boolean(callSession.token),
          });
          setCallStatus('Joining Daily room...');
          const dailyModule = await import('@daily-co/daily-js');
          const DailyIframe = dailyModule.default || dailyModule;
          const callObject = DailyIframe.createCallObject();
          dailyCallRef.current = callObject;

          const syncDailyState = () => {
            if (isMounted) {
              syncDailyParticipantMedia();
            }
          };

          callObject.on('joined-meeting', () => {
            if (!isMounted) {
              return;
            }
            debugLog('daily:joined-meeting');
            setCallStatus('Joined room. Waiting for the other person...');
            syncDailyState();
          });
          callObject.on('participant-joined', (event) => {
            debugLog('daily:participant-joined', event || {});
            syncDailyState();
          });
          callObject.on('participant-updated', (event) => {
            debugLog('daily:participant-updated', event || {});
            syncDailyState();
          });
          callObject.on('participant-left', (event) => {
            debugLog('daily:participant-left', event || {});
            syncDailyState();
          });
          callObject.on('track-started', (event) => {
            debugLog('daily:track-started', event || {});
            syncDailyState();
          });
          callObject.on('track-stopped', (event) => {
            debugLog('daily:track-stopped', event || {});
            syncDailyState();
          });
          callObject.on('left-meeting', () => {
            if (isMounted) {
              debugLog('daily:left-meeting');
              setCallStatus('Call ended');
            }
          });
          callObject.on('error', (event) => {
            if (isMounted) {
              debugLog('daily:error', event || {});
              setCallError(event?.errorMsg || event?.errorMsg?.message || 'Daily could not start the call.');
            }
          });
          callObject.on('camera-error', (event) => {
            if (isMounted) {
              debugLog('daily:camera-error', event || {});
              setCallError(event?.errorMsg || 'Camera or microphone access was blocked.');
            }
          });

          debugLog('daily:join-request', {
            room_url: callSession.room_url,
            token_present: Boolean(callSession.token),
          });
          await callObject.join({
            url: callSession.room_url,
            token: callSession.token,
          });
          debugLog('daily:join-success');

          if (isMounted) {
            syncDailyState();
          }
          return;
        }

        const rtcConfig = callSession.ice_servers
          ? callSession
          : await getRtcConfig();
        debugLog('webrtc:init', {
          mode: callMode,
          canFallbackToDaily,
          turn_required: rtcConfig.turn_required,
          turn_enabled: rtcConfig.turn_enabled,
          ice_servers: rtcConfig.ice_servers,
        });
        if (rtcConfig.turn_required && !rtcConfig.turn_enabled) {
          debugLog('webrtc:turn-unavailable-continuing', {
            mode: callMode,
          });
        }

        let stream;
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            video: {
              width: { ideal: 1280 },
              height: { ideal: 720 },
              frameRate: { ideal: 30, max: 30 },
              facingMode: 'user',
            },
            audio: {
              echoCancellation: true,
              noiseSuppression: true,
              autoGainControl: true,
            },
          });
        } catch (constraintError) {
          debugLog('media:hd-constraints-fallback', {
            name: constraintError?.name,
            message: constraintError?.message,
          });
          stream = await navigator.mediaDevices.getUserMedia({
            video: true,
            audio: true
          });
        }
        debugLog('media:get-user-media-success', {
          audioTracks: stream.getAudioTracks().map(summarizeTrack),
          videoTracks: stream.getVideoTracks().map(summarizeTrack),
        });
        if (!isMounted) {
          stream.getTracks().forEach(track => track.stop());
          return;
        }

        localStreamRef.current = stream;
        attachVideoElementStream(localVideoRef.current, stream, { muted: true });

        // STUN-first for the lowest latency path; escalate to TURN-only when
        // direct/reflexive routes are blocked by strict campus NATs/firewalls.
        const useRelayOnly = forceRelay && Boolean(rtcConfig.turn_enabled);
        peerConnectionRef.current = new RTCPeerConnection({
          iceServers: rtcConfig.ice_servers,
          iceTransportPolicy: useRelayOnly ? 'relay' : 'all',
          bundlePolicy: 'max-bundle',
          rtcpMuxPolicy: 'require',
          iceCandidatePoolSize: 10,
        });
        debugLog('webrtc:peer-created', {
          iceTransportPolicy: useRelayOnly ? 'relay' : 'all',
          iceCandidatePoolSize: 10,
        });
        if (useRelayOnly) {
          setCallStatus('Connecting through relay servers...');
        }

        const attachRemoteStream = (incomingStream) => {
          if (!incomingStream) {
            return;
          }
          remoteStreamRef.current = incomingStream;
          attachVideoElementStream(remoteVideoRef.current, incomingStream);
        };

        const flushPendingIceCandidates = async () => {
          if (!peerConnectionRef.current?.remoteDescription?.type || pendingIceCandidatesRef.current.length === 0) {
            return;
          }

          const queuedCandidates = [...pendingIceCandidatesRef.current];
          pendingIceCandidatesRef.current = [];
          for (const candidate of queuedCandidates) {
            try {
              await peerConnectionRef.current.addIceCandidate(new RTCIceCandidate(candidate));
            } catch (error) {
              console.debug('Queued ICE candidate error:', error);
            }
          }
        };

        const sendOfferIfReady = async () => {
          if (!isInitiator || !remoteReadyRef.current || offerStartedRef.current || !peerConnectionRef.current) {
            debugLog('webrtc:offer-skipped', {
              isInitiator,
              remoteReady: remoteReadyRef.current,
              offerStarted: offerStartedRef.current,
              peerReady: Boolean(peerConnectionRef.current),
            });
            return;
          }

          offerStartedRef.current = true;
          const offer = await peerConnectionRef.current.createOffer();
          await peerConnectionRef.current.setLocalDescription(offer);
          debugLog('webrtc:offer-created', { type: offer.type });

          socketRef.current.emit('offer', {
            offer,
            target_id: matchedUser.user_id,
            call_id: callId
          });
          debugLog('socket:offer-sent', { target_id: matchedUser.user_id });
        };

        stream.getTracks().forEach(track => {
          const sender = peerConnectionRef.current.addTrack(track, stream);
          if (track.kind === 'video') {
            videoSenderRef.current = sender;
          }
        });
        debugLog('webrtc:tracks-added', {
          tracks: stream.getTracks().map(summarizeTrack),
        });

        try {
          const videoSender = videoSenderRef.current;
          if (videoSender) {
            const senderParams = videoSender.getParameters();
            senderParams.degradationPreference = 'balanced';
            if (!senderParams.encodings || senderParams.encodings.length === 0) {
              senderParams.encodings = [{}];
            }
            senderParams.encodings[0].maxBitrate = 1_500_000;
            await videoSender.setParameters(senderParams);
            debugLog('webrtc:sender-tuned', { maxBitrate: 1_500_000 });
          }
        } catch (senderError) {
          debugLog('webrtc:sender-tune-error', { message: senderError?.message });
        }
        // Watchdog: if remote video hasn't arrived in 12s, don't sit on
        // "Negotiating video..." — fall back to Daily when available,
        // otherwise climb the recovery ladder (ICE restart → TURN-only).
        fallbackTimeoutRef.current = window.setTimeout(() => {
          if (remoteVideoReadyRef.current || callProviderRef.current !== 'webrtc') {
            return;
          }
          const stuckDetails = {
            connectionState: peerConnectionRef.current?.connectionState,
            iceConnectionState: peerConnectionRef.current?.iceConnectionState,
          };
          if (canFallbackToDaily) {
            triggerDailyFallback('remote_video_timeout', stuckDetails);
            return;
          }
          debugLog('webrtc:remote-video-timeout', stuckDetails);
          scheduleRecovery('remote_video_timeout');
        }, 12000);

        peerConnectionRef.current.ontrack = (event) => {
          debugLog('webrtc:ontrack', {
            streamCount: event.streams?.length || 0,
            track: summarizeTrack(event.track),
          });
          const incomingStream = event.streams?.[0];
          if (incomingStream) {
            attachRemoteStream(incomingStream);
          } else {
            if (!remoteStreamRef.current) {
              remoteStreamRef.current = new MediaStream();
            }
            remoteStreamRef.current.addTrack(event.track);
            attachRemoteStream(remoteStreamRef.current);
          }

          if (event.track.kind === 'video') {
            const markRemoteVideoReady = () => {
              remoteVideoReadyRef.current = true;
              if (fallbackTimeoutRef.current) {
                window.clearTimeout(fallbackTimeoutRef.current);
                fallbackTimeoutRef.current = null;
              }
              setRemoteVideoReady(true);
              setCallStatus('Connected');
              ensureVideoPlayback(remoteVideoRef.current);
            };

            if (event.track.readyState === 'live' && !event.track.muted) {
              markRemoteVideoReady();
            }
            event.track.onunmute = markRemoteVideoReady;
          }
        };

        // Recovery ladder: 1) ICE restart over the same connection,
        // 2) rebuild TURN-only when the direct path is firewalled,
        // 3) Daily managed relay as the final fallback.
        const escalateConnectionRecovery = async (trigger) => {
          if (!isMounted || !peerConnectionRef.current) {
            return;
          }

          if (isInitiator && !iceRestartAttemptedRef.current) {
            iceRestartAttemptedRef.current = true;
            debugLog('webrtc:ice-restart', { trigger });
            setCallStatus('Reconnecting...');
            try {
              const restartOffer = await peerConnectionRef.current.createOffer({ iceRestart: true });
              await peerConnectionRef.current.setLocalDescription(restartOffer);
              socketRef.current?.emit('offer', {
                offer: restartOffer,
                target_id: matchedUser.user_id,
                call_id: callId,
              });
              return;
            } catch (restartError) {
              debugLog('webrtc:ice-restart-error', { message: restartError?.message });
            }
          }

          if (rtcConfig.turn_enabled && !forceRelay) {
            debugLog('webrtc:relay-escalation', { trigger });
            setCallStatus('Switching to relay servers...');
            setForceRelay(true);
            return;
          }

          if (!triggerDailyFallback('connection_failed_after_recovery', { trigger })) {
            setCallStatus('Connection failed.');
            setCallError('Could not build a stable route to this peer. Skip to the next match or try again.');
          }
        };

        const scheduleRecovery = (trigger) => {
          if (isInitiator) {
            void escalateConnectionRecovery(trigger);
            return;
          }
          // Give the initiator a moment to drive an ICE restart before the
          // answerer tears the connection down for a relay rebuild.
          window.setTimeout(() => {
            const currentIceState = peerConnectionRef.current?.iceConnectionState;
            const currentState = peerConnectionRef.current?.connectionState;
            const connected =
              currentState === 'connected' ||
              currentIceState === 'connected' ||
              currentIceState === 'completed';
            if (!connected && peerConnectionRef.current) {
              void escalateConnectionRecovery(`${trigger}_waited`);
            }
          }, 5000);
        };

        peerConnectionRef.current.onconnectionstatechange = () => {
          const state = peerConnectionRef.current?.connectionState;
          debugLog('webrtc:connection-state', { state });
          if (state === 'failed') {
            setCallStatus('Connection failed. Trying to recover...');
            scheduleRecovery('connection_state_failed');
            return;
          }
          if (state === 'connected') {
            setCallStatus('Connected');
          } else if (state === 'connecting') {
            setCallStatus('Connecting video...');
          } else if (state === 'disconnected') {
            setCallStatus('Connection interrupted...');
          }
        };

        peerConnectionRef.current.oniceconnectionstatechange = () => {
          const iceState = peerConnectionRef.current?.iceConnectionState;
          debugLog('webrtc:ice-connection-state', { iceState });
          if (iceState === 'failed') {
            setCallStatus('Network route failed. Recovering...');
            scheduleRecovery('ice_connection_failed');
            return;
          }
          if (iceState === 'checking') {
            setCallStatus('Checking network route...');
          } else if (iceState === 'connected' || iceState === 'completed') {
            setCallStatus('Connected');
          }
        };

        // Lightweight live quality probe for the in-call badge.
        statsIntervalRef.current = window.setInterval(async () => {
          const pc = peerConnectionRef.current;
          if (!pc || (pc.connectionState !== 'connected' && pc.iceConnectionState !== 'connected' && pc.iceConnectionState !== 'completed')) {
            return;
          }
          try {
            const stats = await pc.getStats();
            let rtt = null;
            let packetsLost = 0;
            let packetsReceived = 0;
            let usingRelay = false;
            stats.forEach((report) => {
              if (report.type === 'candidate-pair' && report.state === 'succeeded' && report.nominated) {
                if (typeof report.currentRoundTripTime === 'number') {
                  rtt = report.currentRoundTripTime;
                }
                const localCandidate = stats.get(report.localCandidateId);
                if (localCandidate?.candidateType === 'relay') {
                  usingRelay = true;
                }
              }
              if (report.type === 'inbound-rtp' && report.kind === 'video') {
                packetsLost = report.packetsLost || 0;
                packetsReceived = report.packetsReceived || 0;
              }
            });

            const previous = statsPrevRef.current;
            const lostDelta = Math.max(0, packetsLost - previous.lost);
            const receivedDelta = Math.max(0, packetsReceived - previous.received);
            statsPrevRef.current = { lost: packetsLost, received: packetsReceived };
            const lossRatio = lostDelta + receivedDelta > 0 ? lostDelta / (lostDelta + receivedDelta) : 0;

            let level = 'good';
            if ((rtt !== null && rtt > 0.4) || lossRatio > 0.08) {
              level = 'poor';
            } else if ((rtt !== null && rtt > 0.2) || lossRatio > 0.03) {
              level = 'fair';
            }
            if (isMounted) {
              setConnectionQuality({ level, relay: usingRelay });
            }
          } catch (statsError) {
            console.debug('Stats probe error:', statsError);
          }
        }, 3000);

        peerConnectionRef.current.onicecandidate = (event) => {
          if (event.candidate) {
            debugLog('webrtc:local-ice-candidate', summarizeIceCandidate(event.candidate));
            socketRef.current.emit('ice_candidate', {
              candidate: event.candidate,
              target_id: matchedUser.user_id,
              call_id: callId,
            });
            debugLog('socket:ice-candidate-sent', { target_id: matchedUser.user_id });
          }
        };

        socketRef.current.on('offer', async (data) => {
          if (data?.from_id !== matchedUser.user_id || data?.call_id !== callId) {
            return;
          }
          debugLog('socket:offer-received', { from_id: data?.from_id });
          await peerConnectionRef.current.setRemoteDescription(new RTCSessionDescription(data.offer));
          debugLog('webrtc:remote-description-set', { type: data?.offer?.type });
          await flushPendingIceCandidates();
          const answer = await peerConnectionRef.current.createAnswer();
          await peerConnectionRef.current.setLocalDescription(answer);
          debugLog('webrtc:answer-created', { type: answer.type });

          socketRef.current.emit('answer', {
            answer,
            target_id: data.from_id,
            call_id: callId
          });
          debugLog('socket:answer-sent', { target_id: data.from_id });
        });

        socketRef.current.on('answer', async (data) => {
          if (data?.from_id !== matchedUser.user_id || data?.call_id !== callId) {
            return;
          }
          debugLog('socket:answer-received', { from_id: data?.from_id });
          await peerConnectionRef.current.setRemoteDescription(new RTCSessionDescription(data.answer));
          debugLog('webrtc:remote-description-set', { type: data?.answer?.type });
          await flushPendingIceCandidates();
        });

        socketRef.current.on('ice_candidate', async (data) => {
          if (!data?.candidate || !peerConnectionRef.current) {
            return;
          }
          if (data?.from_id !== matchedUser.user_id || data?.call_id !== callId) {
            return;
          }
          debugLog('socket:ice-candidate-received', {
            from_id: data?.from_id,
            candidate: summarizeIceCandidate(data.candidate),
          });

          if (!peerConnectionRef.current.remoteDescription?.type) {
            pendingIceCandidatesRef.current.push(data.candidate);
            debugLog('webrtc:ice-candidate-queued', {
              queueLength: pendingIceCandidatesRef.current.length,
            });
            return;
          }

          try {
            await peerConnectionRef.current.addIceCandidate(new RTCIceCandidate(data.candidate));
            debugLog('webrtc:ice-candidate-added', summarizeIceCandidate(data.candidate));
          } catch (error) {
            debugLog('webrtc:ice-candidate-error', {
              message: error?.message,
              candidate: summarizeIceCandidate(data.candidate),
            });
            console.debug('ICE candidate error:', error);
          }
        });

        socketRef.current.on('call_ready', async (data) => {
          if (data?.from_id !== matchedUser.user_id || data?.call_id !== callId) {
            return;
          }
          debugLog('socket:call-ready-received', { from_id: data?.from_id });
          remoteReadyRef.current = true;
          setCallStatus('Peer ready. Negotiating video...');
          try {
            await sendOfferIfReady();
          } catch (error) {
            debugLog('webrtc:offer-start-error', { message: error?.message });
            console.error('Offer start error:', error);
            setCallError(getErrorMessage(error, 'Could not start call signaling.'));
          }
        });

        debugLog('socket:call-ready-sent', { target_id: matchedUser.user_id });
        socketRef.current.emit('call_ready', {
          target_id: matchedUser.user_id,
          call_id: callId,
        });

        if (useRelayOnly && isInitiator) {
          // Mid-call relay rebuild: the peer is already live, so re-offer
          // immediately instead of waiting for a fresh call_ready handshake.
          remoteReadyRef.current = true;
          await sendOfferIfReady();
        }

      } catch (err) {
        debugLog('setup:error', {
          name: err?.name,
          message: getErrorMessage(err, 'Could not start the video call.'),
          status: err?.response?.status,
          detail: err?.response?.data,
        });
        console.error('Call setup error:', err);
        if (isMounted) {
          setCallError(getErrorMessage(err, 'Could not start the video call. Camera, microphone, or network setup is blocking it.'));
        }
      }
    };

    setupCall();

    return () => {
      isMounted = false;
      debugLog('setup:cleanup', { provider: callProviderRef.current });
      if (fallbackTimeoutRef.current) {
        window.clearTimeout(fallbackTimeoutRef.current);
        fallbackTimeoutRef.current = null;
      }
      if (statsIntervalRef.current) {
        window.clearInterval(statsIntervalRef.current);
        statsIntervalRef.current = null;
      }
      if (screenStreamRef.current) {
        screenStreamRef.current.getTracks().forEach(track => track.stop());
        screenStreamRef.current = null;
      }
      videoSenderRef.current = null;
      pendingIceCandidatesRef.current = [];
      if (callProviderRef.current === 'daily' && dailyCallRef.current) {
        try {
          dailyCallRef.current.leave();
        } catch (error) {
          console.debug('Daily leave error:', error);
        }
        try {
          dailyCallRef.current.destroy();
        } catch (error) {
          console.debug('Daily destroy error:', error);
        }
        dailyCallRef.current = null;
      }
      if (callProviderRef.current !== 'daily' && localStreamRef.current) {
        localStreamRef.current.getTracks().forEach(track => track.stop());
      }
      if (remoteVideoElement) {
        remoteVideoElement.srcObject = null;
      }
      if (localVideoElement) {
        localVideoElement.srcObject = null;
      }
      remoteStreamRef.current = null;
      localStreamRef.current = null;
      if (peerConnectionRef.current) {
        peerConnectionRef.current.close();
        peerConnectionRef.current = null;
      }
      if (socketRef.current) {
        socketRef.current.disconnect();
        socketRef.current = null;
      }
    };
  }, [user, matchedUser, callId, isInitiator, mode, providerOverride, forceRelay, handleEndCall, syncDailyParticipantMedia, attachVideoElementStream, debugLog]);

  const toggleMute = () => {
    const nextMuted = !isMuted;
    if (callProviderRef.current === 'daily' && dailyCallRef.current?.setLocalAudio) {
      Promise.resolve(dailyCallRef.current.setLocalAudio(!nextMuted)).catch((error) => {
        console.debug('Daily mute toggle error:', error);
      });
      setIsMuted(nextMuted);
      return;
    }

    if (localStreamRef.current) {
      localStreamRef.current.getAudioTracks().forEach(track => {
        track.enabled = !nextMuted;
      });
      setIsMuted(nextMuted);
    }
  };

  const toggleVideo = () => {
    const nextVideoOff = !isVideoOff;
    if (callProviderRef.current === 'daily' && dailyCallRef.current?.setLocalVideo) {
      Promise.resolve(dailyCallRef.current.setLocalVideo(!nextVideoOff)).catch((error) => {
        console.debug('Daily video toggle error:', error);
      });
      setIsVideoOff(nextVideoOff);
      return;
    }

    if (localStreamRef.current) {
      localStreamRef.current.getVideoTracks().forEach(track => {
        track.enabled = !nextVideoOff;
      });
      setIsVideoOff(nextVideoOff);
    }
  };

  const emitScreenShareState = (active) => {
    socketRef.current?.emit('screen_share', {
      target_id: matchedUser.user_id,
      call_id: callId,
      active,
    });
  };

  const stopScreenShare = async () => {
    const screenStream = screenStreamRef.current;
    screenStreamRef.current = null;
    screenStream?.getTracks().forEach(track => track.stop());

    if (callProviderRef.current === 'daily') {
      try {
        dailyCallRef.current?.stopScreenShare();
      } catch (error) {
        console.debug('Daily stop screen share error:', error);
      }
    } else {
      const cameraTrack = localStreamRef.current?.getVideoTracks()[0] || null;
      try {
        await videoSenderRef.current?.replaceTrack(cameraTrack);
      } catch (error) {
        console.debug('Screen share track restore error:', error);
      }
      attachVideoElementStream(localVideoRef.current, localStreamRef.current, { muted: true });
    }

    emitScreenShareState(false);
    setIsScreenSharing(false);
  };

  const toggleScreenShare = async () => {
    if (!canScreenShare) {
      return;
    }
    if (isScreenSharing) {
      await stopScreenShare();
      return;
    }

    try {
      if (callProviderRef.current === 'daily') {
        await dailyCallRef.current?.startScreenShare();
        setIsScreenSharing(true);
        emitScreenShareState(true);
        return;
      }

      const displayStream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 30, max: 30 } },
        audio: false,
      });
      const screenTrack = displayStream.getVideoTracks()[0];
      if (!screenTrack) {
        return;
      }
      try {
        screenTrack.contentHint = 'detail';
      } catch (hintError) {
        console.debug('Screen track content hint error:', hintError);
      }
      screenStreamRef.current = displayStream;
      // replaceTrack swaps the outgoing frames without renegotiation, so the
      // peer sees the screen instantly on the same connection.
      await videoSenderRef.current?.replaceTrack(screenTrack);
      attachVideoElementStream(localVideoRef.current, displayStream, { muted: true });
      screenTrack.onended = () => {
        void stopScreenShare();
      };
      setIsScreenSharing(true);
      emitScreenShareState(true);
    } catch (error) {
      if (error?.name !== 'NotAllowedError') {
        setCallError(getErrorMessage(error, 'Could not start screen sharing.'));
      }
    }
  };

  const handleSkip = () => {
    if (!onSkip || skipLockRef.current) {
      return;
    }
    skipLockRef.current = true;
    if (socketRef.current) {
      socketRef.current.emit('end_call', {
        target_id: matchedUser.user_id,
        call_id: callId,
      });
    }
    onSkip('skipped');
  };

  const sendMessage = () => {
    if (!newMessage.trim()) return;

    setMessages(prev => [...prev, { from: 'me', text: newMessage }]);

    if (socketRef.current) {
      socketRef.current.emit('chat_message', {
        message: newMessage,
        target_id: matchedUser.user_id,
        call_id: callId,
      });
    }

    setNewMessage('');
  };

  const openChatPanel = () => {
    setChatOpen(true);
    setUnreadMessages(0);
  };

  const toggleChatPanel = () => {
    if (typeof window !== 'undefined' && window.innerWidth >= 1280) {
      setChatOpen(true);
      setUnreadMessages(0);
      return;
    }
    setChatOpen((previous) => !previous);
    setUnreadMessages(0);
  };

  const addFriend = async () => {
    try {
      await axios.post('/api/friends/add', { friend_user_id: matchedUser.user_id });
      setActionFeedback('Friend added.');
    } catch (err) {
      console.error('Add friend error:', err);
      setCallError(getErrorMessage(err, 'Could not add this user as a friend.'));
    }
  };

  const blockMatchedUser = async () => {
    setActionLoading('block');
    setCallError('');
    try {
      await axios.post('/api/safety/block', {
        target_user_id: matchedUser.user_id,
        reason: `Blocked during call ${callId}`,
      });
      setActionFeedback('User blocked. The call will end now.');
      handleEndCall();
    } catch (error) {
      setCallError(getErrorMessage(error, 'Could not block this user right now.'));
    } finally {
      setActionLoading('');
    }
  };

  const submitReport = async () => {
    setActionLoading('report');
    setCallError('');
    try {
      await axios.post('/api/safety/report', {
        reported_user_id: matchedUser.user_id,
        reason: reportReason,
        details: reportDetails.trim(),
        call_id: callId,
        auto_block: true,
      });
      setActionFeedback('Report submitted. The user has been blocked from your account.');
      setReportOpen(false);
      handleEndCall();
    } catch (error) {
      setCallError(getErrorMessage(error, 'Could not submit the report.'));
    } finally {
      setActionLoading('');
    }
  };

  const modeColors = {
    same_college: 'bg-accent-mint',
    same_wifi: 'bg-accent-yellow',
    cross_college: 'bg-accent-lilac',
    friend: 'bg-primary/40'
  };

  const modeLabels = {
    same_college: 'Same College',
    same_wifi: 'Same Network',
    cross_college: 'Cross College',
    friend: 'Friend Call'
  };
  const remoteInitial = matchedUser.name?.trim()?.charAt(0)?.toUpperCase() || '?';
  const callControlButtonClass = 'btn-brutal flex min-h-[56px] w-full items-center justify-center px-3 py-3 sm:min-h-[60px] sm:w-auto sm:min-w-[64px]';

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="relative grid min-h-[calc(100vh-200px)] gap-4 pb-24 xl:grid-cols-[minmax(0,1fr)_380px] xl:pb-0"
    >
      {callError && (
        <div className="absolute left-4 right-4 top-4 z-30 bg-red-100 border-2 border-red-500 px-4 py-3 text-red-700 shadow-brutal sm:right-auto sm:max-w-md">
          {callError}
        </div>
      )}

      {actionFeedback && (
        <div className="absolute left-4 right-4 top-20 z-30 bg-accent-mint border-2 border-border px-4 py-3 shadow-brutal sm:left-auto sm:right-4 sm:top-4 sm:w-auto">
          {actionFeedback}
        </div>
      )}

      <div className="min-w-0 flex flex-col gap-4">
        <div className={`relative min-h-[56vh] overflow-hidden border-2 border-border shadow-brutal sm:min-h-[68vh] ${modeColors[mode]}`}>
          <video
            ref={remoteVideoRef}
            autoPlay
            playsInline
            onLoadedMetadata={() => ensureVideoPlayback(remoteVideoRef.current)}
            className={`h-full w-full ${remoteScreenSharing ? 'bg-black object-contain' : 'object-cover'}`}
          />
          <div className="absolute inset-0 bg-gradient-to-b from-black/35 via-transparent to-black/70 pointer-events-none" />
          <div className="absolute left-3 right-3 top-3 z-10 flex flex-col gap-3 sm:left-4 sm:right-4 sm:top-4 sm:flex-row sm:items-start sm:justify-between">
            <div className="flex max-w-full items-center gap-3 rounded-[24px] border-2 border-white/30 bg-surface/90 px-4 py-3 text-text-primary backdrop-blur-xl sm:max-w-[70%]">
              <div className="flex h-11 w-11 items-center justify-center rounded-full bg-primary font-heading text-lg font-black text-text-primary">
                {remoteInitial}
              </div>
              <div className="min-w-0">
                <p className="truncate font-heading text-lg font-bold">{matchedUser.name}</p>
                <p className="truncate text-sm text-text-secondary">{matchedUser.college}</p>
              </div>
            </div>
            <div className="flex flex-row flex-wrap items-center gap-2 self-start sm:flex-col sm:items-end">
              <div className="rounded-[24px] border border-white/20 bg-black/60 px-4 py-3 text-white backdrop-blur-xl">
                <div className="flex items-center gap-2 text-sm font-bold">
                  <Radio className="w-4 h-4" strokeWidth={2.5} />
                  {callStatus}
                </div>
              </div>
              {connectionQuality && (
                <div className="flex items-center gap-2 rounded-full border border-white/20 bg-black/60 px-3 py-1.5 text-xs font-bold text-white backdrop-blur-xl">
                  <Activity className="h-3.5 w-3.5" strokeWidth={2.5} />
                  <span
                    className={`h-2 w-2 rounded-full ${
                      connectionQuality.level === 'good'
                        ? 'bg-green-400'
                        : connectionQuality.level === 'fair'
                          ? 'bg-yellow-400'
                          : 'bg-red-400'
                    }`}
                  />
                  {connectionQuality.level === 'good' ? 'Strong' : connectionQuality.level === 'fair' ? 'Okay' : 'Weak'}
                  {connectionQuality.relay && <span className="text-white/70">· Relay</span>}
                </div>
              )}
              {remoteScreenSharing && (
                <div className="flex items-center gap-2 rounded-full border border-white/20 bg-secondary/85 px-3 py-1.5 text-xs font-bold text-white backdrop-blur-xl">
                  <ScreenShare className="h-3.5 w-3.5" strokeWidth={2.5} />
                  Sharing screen
                </div>
              )}
              {purposeInfo && (
                <div
                  data-testid="call-purpose"
                  className="flex items-center gap-2 rounded-full border border-white/20 bg-black/60 px-3 py-1.5 text-xs font-bold text-white backdrop-blur-xl"
                >
                  <purposeInfo.icon className="h-3.5 w-3.5" strokeWidth={2.5} />
                  {purposeInfo.label}
                </div>
              )}
            </div>
          </div>

          <div className="absolute bottom-3 left-3 z-10 flex items-center gap-2 rounded-full border-2 border-border bg-surface/85 px-3 py-2 backdrop-blur-xl sm:bottom-4 sm:left-4">
            <span className="h-2.5 w-2.5 rounded-full bg-secondary" />
            <span className="text-xs font-bold uppercase tracking-[0.24em]">{modeLabels[mode]}</span>
          </div>

          {!remoteVideoReady && (
            <div className="absolute inset-0 flex items-center justify-center bg-black/35 backdrop-blur-[2px]">
              <div className="max-w-sm border-2 border-border bg-surface/90 px-6 py-5 text-center shadow-brutal">
                <p className="font-heading text-xl font-bold mb-2">Getting {matchedUser.name}&apos;s video ready</p>
                <p className="text-sm text-text-secondary">{callStatus}</p>
              </div>
            </div>
          )}

          <div className="absolute bottom-3 right-3 z-10 w-28 overflow-hidden rounded-[28px] border-2 border-border bg-text-primary shadow-brutal sm:bottom-4 sm:right-4 sm:w-36 lg:w-52">
            <div className="relative aspect-video">
              <video
                ref={localVideoRef}
                autoPlay
                playsInline
                muted
                className="h-full w-full object-cover"
              />
              <div className="absolute inset-x-0 bottom-0 bg-black/55 px-3 py-2 text-sm font-bold text-white backdrop-blur-md">
                {isScreenSharing ? 'Your screen' : 'You'}
              </div>
            </div>
          </div>
        </div>

        {/* Controls sit right under the video; the prompts follow. Side by side,
            the control row left the prompts a few pixels wide. */}
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-4 gap-2 rounded-none border-2 border-border bg-surface/85 px-3 py-3 shadow-brutal backdrop-blur-xl sm:flex sm:flex-wrap sm:items-center sm:justify-center sm:gap-3 sm:px-4 sm:py-4">
            <button
              data-testid="toggle-mute-btn"
              onClick={toggleMute}
              className={`${callControlButtonClass} ${isMuted ? 'bg-red-500 text-white' : 'bg-surface'}`}
              aria-label={isMuted ? 'Unmute microphone' : 'Mute microphone'}
              title={isMuted ? 'Unmute microphone' : 'Mute microphone'}
            >
              {isMuted ? <MicOff strokeWidth={2.5} /> : <Mic strokeWidth={2.5} />}
            </button>

            <button
              data-testid="toggle-video-btn"
              onClick={toggleVideo}
              className={`${callControlButtonClass} ${isVideoOff ? 'bg-red-500 text-white' : 'bg-surface'}`}
              aria-label={isVideoOff ? 'Turn camera on' : 'Turn camera off'}
              title={isVideoOff ? 'Turn camera on' : 'Turn camera off'}
            >
              {isVideoOff ? <VideoOff strokeWidth={2.5} /> : <Video strokeWidth={2.5} />}
            </button>

            {canScreenShare && (
              <button
                data-testid="toggle-screenshare-btn"
                onClick={toggleScreenShare}
                className={`${callControlButtonClass} ${isScreenSharing ? 'bg-secondary text-white' : 'bg-surface'}`}
                aria-label={isScreenSharing ? 'Stop sharing screen' : 'Share screen'}
                title={isScreenSharing ? 'Stop sharing screen' : 'Share screen'}
              >
                {isScreenSharing ? <ScreenShareOff strokeWidth={2.5} /> : <ScreenShare strokeWidth={2.5} />}
              </button>
            )}

            <button
              data-testid="chat-btn"
              onClick={toggleChatPanel}
              className={`${callControlButtonClass} relative ${chatOpen ? 'bg-secondary text-white' : 'bg-surface'}`}
              aria-label={chatOpen ? 'Close chat' : 'Open chat'}
              title={chatOpen ? 'Close chat' : 'Open chat'}
            >
              <span className="flex items-center gap-2">
                <MessageSquare strokeWidth={2.5} />
                <span className="hidden xl:inline">Chat</span>
                {unreadMessages > 0 && (
                  <span className="rounded-full bg-primary px-2 py-0.5 text-xs text-text-primary">
                    {unreadMessages}
                  </span>
                )}
              </span>
            </button>

            <button
              data-testid="add-friend-btn"
              onClick={addFriend}
              className={`${callControlButtonClass} bg-accent-mint`}
              aria-label="Add friend"
              title="Add friend"
            >
              <UserPlus strokeWidth={2.5} />
            </button>

            <button
              onClick={() => setReportOpen(true)}
              className={`${callControlButtonClass} bg-accent-yellow`}
              title="Report user"
              aria-label="Report user"
            >
              <Flag strokeWidth={2.5} />
            </button>

            <button
              onClick={blockMatchedUser}
              disabled={actionLoading === 'block'}
              className={`${callControlButtonClass} bg-red-100 text-red-700`}
              title="Block user"
              aria-label="Block user"
            >
              <Ban strokeWidth={2.5} />
            </button>

            {onSkip && (
              <button
                data-testid="skip-next-btn"
                onClick={handleSkip}
                className={`${callControlButtonClass} bg-secondary text-white`}
                aria-label="Skip to the next match"
                title="Skip to the next match"
              >
                <span className="flex items-center gap-2">
                  <SkipForward strokeWidth={2.5} />
                  <span className="hidden lg:inline">Next</span>
                </span>
              </button>
            )}

            <button
              data-testid="end-call-btn"
              onClick={handleEndCall}
              className={`${callControlButtonClass} bg-red-500 text-white`}
              aria-label="End call"
              title="End call"
            >
              <PhoneOff strokeWidth={2.5} />
            </button>
          </div>

          <div className="border-2 border-border bg-gradient-to-r from-surface/90 via-white/75 to-accent-lilac/35 p-5 shadow-brutal backdrop-blur-xl">
            <div>
              <p className="mb-2 text-xs font-bold uppercase tracking-[0.24em] text-text-secondary">Conversation Momentum</p>
              <h3 className="font-heading text-2xl font-bold">
                {purposeInfo ? `You both chose ${purposeInfo.label}.` : 'Keep it flowing without dead air.'}
              </h3>
              <p className="mt-2 max-w-2xl text-sm text-text-secondary">
                {purposeInfo
                  ? 'The prompts below fit that purpose. Keep chat open and start talking before the video fully stabilizes.'
                  : 'Use the prompts, keep chat open, and start talking before the video fully stabilizes.'}
              </p>
            </div>
            {iceBreakers.length > 0 && (
              <div className="mt-4 flex flex-wrap gap-3">
                {iceBreakers.slice(0, 4).map((ib, i) => (
                  <button
                    key={i}
                    onClick={() => setNewMessage(ib)}
                    className="rounded-full border-2 border-border bg-accent-lilac/80 px-4 py-2 text-left text-sm font-medium transition-all hover:-translate-y-0.5 hover:shadow-brutal"
                  >
                    {ib}
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {!chatOpen && (
        <button
          onClick={openChatPanel}
          className="fixed inset-x-4 bottom-4 z-30 border-2 border-border bg-surface/85 px-4 py-3 shadow-brutal backdrop-blur-2xl sm:inset-x-auto sm:right-6 sm:bottom-6 xl:hidden"
        >
          <span className="flex items-center gap-2 font-bold">
            <Bell className="w-4 h-4" strokeWidth={2.5} />
            Open Chat
            {unreadMessages > 0 && (
              <span className="min-w-[24px] rounded-full bg-primary px-2 py-0.5 text-xs text-text-primary">
                {unreadMessages}
              </span>
            )}
          </span>
        </button>
      )}

      <motion.aside
        initial={{ x: 24, opacity: 0 }}
        animate={{ x: 0, opacity: 1 }}
        className={`${chatOpen ? 'fixed inset-x-3 top-16 bottom-4 z-20 flex sm:inset-x-4 sm:top-20 sm:bottom-6' : 'hidden'} xl:static xl:inset-auto xl:z-auto xl:flex xl:min-h-0 xl:h-auto flex-col overflow-hidden border-2 border-border bg-gradient-to-b from-surface/88 via-white/76 to-accent-lilac/38 shadow-brutal backdrop-blur-2xl`}
      >
          <div className="border-b-2 border-border px-5 py-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-xs font-bold uppercase tracking-[0.24em] text-text-secondary">In-Call Chat</p>
                <h3 className="mt-1 font-heading text-xl font-bold sm:text-2xl">Say something before it gets awkward.</h3>
                <p className="mt-2 text-sm text-text-secondary">
                  Chat stays obvious here while the call connects, stabilizes, and flows.
                </p>
              </div>
              <button onClick={() => setChatOpen(false)} className="btn-brutal bg-surface !min-w-[52px] !px-3 !py-3 xl:hidden" aria-label="Close chat">
                <X strokeWidth={2.5} />
              </button>
            </div>
          </div>

          <div className="border-b-2 border-border px-5 py-4">
            <div className="flex flex-wrap gap-2">
              {iceBreakers.slice(0, 4).map((ib, index) => (
                <button
                  key={index}
                  onClick={() => setNewMessage(ib)}
                  className="rounded-full border-2 border-border bg-accent-yellow/70 px-3 py-2 text-left text-sm transition-all hover:-translate-y-0.5 hover:shadow-brutal"
                >
                  {ib}
                </button>
              ))}
              {iceBreakers.length === 0 && (
                <p className="text-sm text-text-secondary">Ice breakers will show up here when ready.</p>
              )}
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
            <div className="space-y-3">
              {messages.length === 0 && (
                <div className="rounded-[28px] border-2 border-dashed border-border bg-white/45 px-5 py-6 text-center">
                  <Sparkles className="mx-auto mb-3 h-6 w-6" strokeWidth={2.5} />
                  <p className="font-heading text-lg font-bold">Break the silence.</p>
                  <p className="mt-1 text-sm text-text-secondary">Your messages will land here instantly while the call warms up.</p>
                </div>
              )}
              {messages.map((msg, i) => (
                <div
                  key={i}
                  className={`max-w-[84%] rounded-[24px] border-2 border-border px-4 py-3 shadow-sm ${
                    msg.from === 'me'
                      ? 'ml-auto bg-primary/92 text-text-primary'
                      : 'mr-auto bg-white/68 backdrop-blur-md'
                  }`}
                >
                  {msg.text}
                </div>
              ))}
              <div ref={messagesEndRef} />
            </div>
          </div>

          <div className="border-t-2 border-border bg-surface/80 px-5 py-4 backdrop-blur-xl">
            <div className="flex items-end gap-3">
              <input
                type="text"
                value={newMessage}
                onChange={(e) => setNewMessage(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && sendMessage()}
                placeholder="Type a message..."
                className="input-brutal flex-1 !rounded-[22px] !p-3"
              />
              <button onClick={sendMessage} className="btn-primary !min-w-[56px] !rounded-[22px] !px-4 !py-3" aria-label="Send message">
                <Send strokeWidth={2.5} className="w-5 h-5" />
              </button>
            </div>
          </div>
      </motion.aside>

      {reportOpen && (
        <div className="fixed inset-x-4 bottom-4 z-30 card-brutal bg-surface md:inset-x-auto md:right-4 md:bottom-24 md:w-[24rem]">
          <div className="flex items-center justify-between mb-4">
            <h3 className="font-heading text-lg font-bold">Report User</h3>
            <button onClick={() => setReportOpen(false)} className="btn-brutal bg-surface !min-w-[48px] !px-3 !py-3" aria-label="Close report dialog">
              <X strokeWidth={2.5} />
            </button>
          </div>

          <div className="grid grid-cols-2 gap-2 mb-4">
            {reportReasonOptions.map((option) => (
              <button
                key={option.id}
                onClick={() => setReportReason(option.id)}
                className={`p-3 border-2 border-border text-sm font-bold text-left ${
                  reportReason === option.id ? 'bg-primary' : 'bg-background'
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>

          <textarea
            value={reportDetails}
            onChange={(event) => setReportDetails(event.target.value)}
            className="input-brutal min-h-[110px] mb-4"
            placeholder="Add context for moderation review."
          />

          <div className="flex gap-3">
            <button
              onClick={submitReport}
              disabled={actionLoading === 'report'}
              className="btn-primary flex-1"
            >
              {actionLoading === 'report' ? 'Submitting...' : 'Submit Report'}
            </button>
            <button
              onClick={() => setReportOpen(false)}
              className="btn-brutal bg-surface"
            >
              Cancel
            </button>
          </div>

          <p className="mt-3 text-sm text-text-secondary">
            Reports auto-block this user from future matches and chats on your account.
          </p>
        </div>
      )}
    </motion.div>
  );
};

// Friends Tab
const FriendsTab = ({ onStartFriendCall, realtimeReady, outgoingFriendCall }) => {
  const [friends, setFriends] = useState([]);
  const [loading, setLoading] = useState(true);
  const [chatFriend, setChatFriend] = useState(null);
  const [chatMessages, setChatMessages] = useState([]);
  const [chatDraft, setChatDraft] = useState('');
  const [chatLoading, setChatLoading] = useState(false);
  const [chatSending, setChatSending] = useState(false);
  const [chatError, setChatError] = useState('');

  const loadFriendMessages = useCallback(async (friendId, preserveScroll = false) => {
    setChatLoading(!preserveScroll);
    setChatError('');
    try {
      const { data } = await axios.get(`/api/friends/messages/${friendId}`);
      setChatMessages(data.messages || []);
    } catch (error) {
      setChatError(getErrorMessage(error, 'Could not load this friend chat.'));
    } finally {
      setChatLoading(false);
    }
  }, []);

  useEffect(() => {
    const fetchFriends = async () => {
      try {
        const { data } = await axios.get('/api/friends');
        setFriends(data.friends || []);
      } catch (e) {
        console.error('Error fetching friends:', e);
      } finally {
        setLoading(false);
      }
    };
    fetchFriends();
  }, []);

  useEffect(() => {
    if (!chatFriend) {
      return undefined;
    }

    loadFriendMessages(chatFriend.user_id);
    const interval = setInterval(() => {
      loadFriendMessages(chatFriend.user_id, true);
    }, 4000);

    return () => clearInterval(interval);
  }, [chatFriend, loadFriendMessages]);

  const openFriendChat = (friend) => {
    setChatFriend(friend);
    setChatDraft('');
  };

  const sendFriendMessage = async () => {
    if (!chatFriend || !chatDraft.trim()) {
      return;
    }

    setChatSending(true);
    setChatError('');
    try {
      await axios.post('/api/friends/messages', {
        receiver_id: chatFriend.user_id,
        content: chatDraft.trim(),
      });
      setChatDraft('');
      await loadFriendMessages(chatFriend.user_id, true);
    } catch (error) {
      setChatError(getErrorMessage(error, 'Could not send your message.'));
    } finally {
      setChatSending(false);
    }
  };

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Loader2 className="w-8 h-8 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -20 }}
    >
      <h2 className="font-heading text-3xl font-black mb-6">Your Friends</h2>

      {friends.length === 0 ? (
        <div className="card-brutal text-center py-12">
          <Users className="w-16 h-16 mx-auto mb-4 text-text-secondary" strokeWidth={2} />
          <h3 className="font-heading text-xl font-bold mb-2">No friends yet</h3>
          <p className="text-text-secondary">Start connecting to add friends!</p>
        </div>
      ) : (
        <div className="grid md:grid-cols-2 lg:grid-cols-3 gap-4">
          {friends.map((friend) => (
            <div key={friend.user_id} className="card-brutal">
              <div className="flex items-center gap-4">
                <div className="w-12 h-12 bg-primary border-2 border-border flex items-center justify-center">
                  <span className="font-heading font-bold text-xl">
                    {friend.name?.[0]?.toUpperCase()}
                  </span>
                </div>
                <div>
                  <h3 className="font-bold">{friend.name}</h3>
                  <p className="text-sm text-text-secondary">{friend.college}</p>
                </div>
              </div>

              <div className="mt-4 flex flex-wrap gap-2">
                {friend.interests?.slice(0, 3).map((interest) => (
                  <span key={interest} className="px-2 py-1 bg-accent-lilac border border-border text-xs font-bold">
                    {interest}
                  </span>
                ))}
              </div>

              <div className="mt-4 flex flex-col gap-2 sm:flex-row">
                <button
                  onClick={() => onStartFriendCall(friend)}
                  disabled={!realtimeReady}
                  className="btn-primary w-full flex-1 justify-center !py-2 text-sm disabled:opacity-60"
                >
                  <Video className="w-4 h-4 inline mr-1" strokeWidth={2.5} /> Call
                </button>
                <button
                  onClick={() => openFriendChat(friend)}
                  className="btn-brutal bg-surface w-full justify-center !py-2 text-sm"
                >
                  <MessageSquare className="w-4 h-4 inline mr-1" strokeWidth={2.5} /> Chat
                </button>
              </div>

              {outgoingFriendCall?.friend?.user_id === friend.user_id && (
                <p className="mt-3 text-sm font-bold text-text-secondary">
                  {outgoingFriendCall.status === 'ringing' ? 'Ringing...' : 'Starting call...'}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {!realtimeReady && (
        <div className="mt-6 border-2 border-border bg-accent-yellow px-4 py-3 shadow-brutal">
          Friend calling is still connecting to realtime services. Wait a few seconds and try again.
        </div>
      )}

      {chatFriend && (
        <div className="fixed inset-0 z-50 bg-black/35 backdrop-blur-sm p-4 md:p-8">
          <div className="mx-auto flex h-full max-w-2xl flex-col border-2 border-border bg-surface shadow-brutal">
            <div className="flex items-center justify-between border-b-2 border-border px-5 py-4">
              <div>
                <h3 className="font-heading text-2xl font-black">{chatFriend.name}</h3>
                <p className="text-sm text-text-secondary">{chatFriend.college}</p>
              </div>
              <button onClick={() => setChatFriend(null)} className="btn-brutal bg-surface !p-3">
                <X strokeWidth={2.5} />
              </button>
            </div>

            {chatError && (
              <div className="m-4 border-2 border-red-500 bg-red-100 px-4 py-3 text-red-700">
                {chatError}
              </div>
            )}

            <div className="flex-1 overflow-y-auto bg-background/60 px-5 py-5">
              {chatLoading ? (
                <div className="flex justify-center py-10">
                  <Loader2 className="w-8 h-8 animate-spin text-primary" />
                </div>
              ) : chatMessages.length === 0 ? (
                <div className="border-2 border-dashed border-border bg-white/60 px-6 py-10 text-center">
                  <p className="font-bold">No messages yet</p>
                  <p className="text-sm text-text-secondary">Start the conversation with your friend here.</p>
                </div>
              ) : (
                <div className="space-y-3">
                  {chatMessages.map((message) => {
                    const isMine = message.sender_id !== chatFriend.user_id;
                    return (
                      <div
                        key={message.message_id}
                        className={`max-w-[80%] border-2 border-border px-4 py-3 shadow-sm ${
                          isMine ? 'ml-auto bg-primary/90' : 'bg-white/75'
                        }`}
                      >
                        <p>{message.content}</p>
                        <p className="mt-2 text-xs text-text-secondary">
                          {new Date(message.created_at).toLocaleString()}
                        </p>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="border-t-2 border-border bg-surface/90 px-5 py-4">
              <div className="flex gap-3">
                <textarea
                  value={chatDraft}
                  onChange={(event) => setChatDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && !event.shiftKey) {
                      event.preventDefault();
                      void sendFriendMessage();
                    }
                  }}
                  className="input-brutal min-h-[88px] flex-1"
                  placeholder={`Message ${chatFriend.name}...`}
                />
                <button
                  onClick={sendFriendMessage}
                  disabled={chatSending}
                  className="btn-primary self-end"
                >
                  {chatSending ? 'Sending...' : 'Send'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
};

// History Tab
const HistoryTab = () => {
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchHistory = async () => {
      try {
        const { data } = await axios.get('/api/calls/history');
        setHistory(data.calls || []);
      } catch (e) {
        console.error('Error fetching history:', e);
      } finally {
        setLoading(false);
      }
    };
    fetchHistory();
  }, []);

  const modeLabels = {
    same_college: { label: 'Same College', color: 'bg-accent-mint' },
    same_wifi: { label: 'Same Network', color: 'bg-accent-yellow' },
    cross_college: { label: 'Cross College', color: 'bg-accent-lilac' },
    friend: { label: 'Friend Call', color: 'bg-primary/40' }
  };

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <Loader2 className="w-8 h-8 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -20 }}
    >
      <h2 className="font-heading text-3xl font-black mb-6">Call History</h2>

      {history.length === 0 ? (
        <div className="card-brutal text-center py-12">
          <History className="w-16 h-16 mx-auto mb-4 text-text-secondary" strokeWidth={2} />
          <h3 className="font-heading text-xl font-bold mb-2">No calls yet</h3>
          <p className="text-text-secondary">Your call history will appear here</p>
        </div>
      ) : (
        <div className="space-y-4">
          {history.map((call) => (
            <div key={call.call_id} className="card-brutal flex items-center justify-between">
              <div className="flex items-center gap-4">
                <div className={`w-12 h-12 ${modeLabels[call.mode]?.color || 'bg-surface'} border-2 border-border flex items-center justify-center`}>
                  <Phone strokeWidth={2.5} />
                </div>
                <div>
                  <h3 className="font-bold">{call.other_user?.name || 'Unknown'}</h3>
                  <p className="text-sm text-text-secondary">
                    {call.other_user?.college} • {modeLabels[call.mode]?.label}
                    {call.mode !== 'friend' && getMatchPurpose(call.purpose) && (
                      <> • {getMatchPurpose(call.purpose).label}</>
                    )}
                  </p>
                </div>
              </div>

              <div className="text-right">
                <p className="text-sm text-text-secondary">
                  {new Date(call.created_at).toLocaleDateString()}
                </p>
                {Number.isFinite(call.duration) && (
                  <p className="text-sm font-bold">{formatCallDuration(call.duration)}</p>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </motion.div>
  );
};

// Profile Tab
const ProfileTab = () => {
  const { user, logout, checkAuth } = useAuth();
  const [name, setName] = useState(user?.name || '');
  const [bio, setBio] = useState(user?.bio || '');
  const [interests, setInterests] = useState(user?.interests || []);
  const [lookingFor, setLookingFor] = useState(user?.looking_for || []);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [blockedUsers, setBlockedUsers] = useState([]);
  const [loadingBlocks, setLoadingBlocks] = useState(true);
  const [blocksError, setBlocksError] = useState('');
  const [unblockingUserId, setUnblockingUserId] = useState('');

  const interestOptions = ['Coding', 'Design', 'Business', 'Music', 'Sports', 'Art', 'Gaming', 'Reading', 'Travel', 'Fitness'];
  const lookingForOptions = [
    { id: 'study_buddy', label: 'Study Buddy', icon: BookOpen },
    { id: 'networking', label: 'Networking', icon: Users },
    { id: 'cofounder', label: 'Co-founder', icon: Briefcase },
    { id: 'love', label: 'Love', icon: Heart },
  ];

  const toggleInterest = (interest) => {
    setInterests(prev =>
      prev.includes(interest) ? prev.filter(i => i !== interest) : [...prev, interest]
    );
  };

  const toggleLookingFor = (item) => {
    setLookingFor(prev =>
      prev.includes(item) ? prev.filter(i => i !== item) : [...prev, item]
    );
  };

  const loadBlockedUsers = useCallback(async () => {
    setLoadingBlocks(true);
    setBlocksError('');
    try {
      const { data } = await axios.get('/api/safety/blocks');
      setBlockedUsers(data.blocked_users || []);
    } catch (error) {
      setBlocksError(getErrorMessage(error, 'Could not load blocked users.'));
    } finally {
      setLoadingBlocks(false);
    }
  }, []);

  useEffect(() => {
    setName(user?.name || '');
    setBio(user?.bio || '');
    setInterests(user?.interests || []);
    setLookingFor(user?.looking_for || []);
  }, [user]);

  useEffect(() => {
    loadBlockedUsers();
  }, [loadBlockedUsers]);

  const saveProfile = async () => {
    setSaving(true);
    setSaveError('');
    try {
      await axios.put('/api/users/profile', {
        name,
        bio,
        interests,
        looking_for: lookingFor,
      });
      await checkAuth();
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (error) {
      console.error('Save error:', error);
      setSaveError(getErrorMessage(error, 'Could not save your profile.'));
    } finally {
      setSaving(false);
    }
  };

  const unblockUser = async (targetUserId) => {
    setUnblockingUserId(targetUserId);
    setBlocksError('');
    try {
      await axios.delete(`/api/safety/block/${targetUserId}`);
      await loadBlockedUsers();
    } catch (error) {
      setBlocksError(getErrorMessage(error, 'Could not unblock this user.'));
    } finally {
      setUnblockingUserId('');
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -20 }}
    >
      <h2 className="font-heading text-3xl font-black mb-6">Your Profile</h2>

      {saveError && (
        <div className="bg-red-100 border-2 border-red-500 p-4 mb-6 text-red-700">
          {saveError}
        </div>
      )}

      <div className="grid lg:grid-cols-2 gap-6">
        <div className="card-brutal">
          <h3 className="font-heading text-xl font-bold mb-4">Basic Info</h3>

          <div className="space-y-4">
            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">Name</label>
              <input
                data-testid="profile-name-input"
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="input-brutal"
              />
            </div>

            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">Email</label>
              <input
                type="email"
                value={user?.email}
                disabled
                className="input-brutal bg-gray-100"
              />
            </div>

            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">College</label>
              <input
                type="text"
                value={user?.college}
                disabled
                className="input-brutal bg-gray-100"
              />
            </div>

            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">Bio</label>
              <textarea
                data-testid="profile-bio-input"
                value={bio}
                onChange={(e) => setBio(e.target.value)}
                className="input-brutal min-h-[100px]"
                placeholder="Tell others about yourself..."
              />
            </div>
          </div>
        </div>

        <div className="space-y-6">
          <div className="card-brutal">
            <h3 className="font-heading text-xl font-bold mb-4">Looking For</h3>
            <div className="grid grid-cols-2 gap-3">
              {lookingForOptions.map((opt) => (
                <button
                  key={opt.id}
                  data-testid={`profile-looking-${opt.id}`}
                  onClick={() => toggleLookingFor(opt.id)}
                  className={`p-4 border-2 border-border flex items-center gap-3 transition-all
                    ${lookingFor.includes(opt.id) ? 'bg-primary shadow-brutal' : 'bg-surface hover:shadow-brutal'}`}
                >
                  <opt.icon strokeWidth={2.5} className="w-5 h-5" />
                  <span className="font-bold text-sm">{opt.label}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="card-brutal">
            <h3 className="font-heading text-xl font-bold mb-4">Interests</h3>
            <div className="flex flex-wrap gap-2">
              {interestOptions.map((interest) => (
                <button
                  key={interest}
                  data-testid={`profile-interest-${interest.toLowerCase()}`}
                  onClick={() => toggleInterest(interest)}
                  className={`px-4 py-2 border-2 border-border text-sm font-bold transition-all
                    ${interests.includes(interest) ? 'bg-secondary text-white shadow-brutal' : 'bg-surface'}`}
                >
                  {interest}
                </button>
              ))}
            </div>
          </div>

          <div className="card-brutal">
            <div className="flex items-center gap-3 mb-4">
              <ShieldAlert className="w-6 h-6" strokeWidth={2.5} />
              <h3 className="font-heading text-xl font-bold">Safety</h3>
            </div>

            {blocksError && (
              <div className="bg-red-100 border-2 border-red-500 p-3 mb-4 text-red-700 text-sm">
                {blocksError}
              </div>
            )}

            {loadingBlocks ? (
              <div className="flex justify-center py-6">
                <Loader2 className="w-6 h-6 animate-spin text-primary" />
              </div>
            ) : blockedUsers.length === 0 ? (
              <p className="text-text-secondary text-sm">You have not blocked anyone.</p>
            ) : (
              <div className="space-y-3">
                {blockedUsers.map((blockedUser) => (
                  <div key={blockedUser.user_id} className="border-2 border-border p-3 bg-background">
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <div>
                        <p className="font-bold">{blockedUser.name}</p>
                        <p className="text-sm text-text-secondary">{blockedUser.college}</p>
                      </div>
                      <button
                        onClick={() => unblockUser(blockedUser.user_id)}
                        disabled={unblockingUserId === blockedUser.user_id}
                        className="btn-brutal bg-surface w-full justify-center !py-2 sm:w-auto"
                      >
                        {unblockingUserId === blockedUser.user_id ? 'Removing...' : 'Unblock'}
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <p className="mt-4 text-sm text-text-secondary">
              Reports auto-block users and stop future matches, chats, and calls from your account.
            </p>
          </div>
        </div>
      </div>

      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:gap-4">
        <button
          data-testid="save-profile-btn"
          onClick={saveProfile}
          disabled={saving}
          className="btn-primary w-full justify-center sm:w-auto"
        >
          {saving ? (
            <Loader2 className="animate-spin mr-2" />
          ) : saved ? (
            <Check className="mr-2" strokeWidth={2.5} />
          ) : null}
          {saved ? 'Saved!' : 'Save Changes'}
        </button>

        <button
          data-testid="logout-profile-btn"
          onClick={logout}
          className="btn-brutal bg-red-100 text-red-700 w-full justify-center sm:w-auto"
        >
          <LogOut className="mr-2 inline" strokeWidth={2.5} />
          Logout
        </button>
      </div>
    </motion.div>
  );
};

// App Router
const AppRouter = () => {
  const location = useLocation();

  // Handle OAuth callback synchronously
  if (location.hash?.includes('session_id=')) {
    return <AuthCallback />;
  }

  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/forgot-password" element={<LoginPage initialMode="forgot-email" />} />
      <Route path="/signup" element={<SignupPage />} />
      <Route path="/auth/callback" element={<AuthCallback />} />
      <Route
        path="/dashboard"
        element={
          <ProtectedRoute>
            <Dashboard />
          </ProtectedRoute>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
};

// Main App
function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </BrowserRouter>
  );
}

export default App;
