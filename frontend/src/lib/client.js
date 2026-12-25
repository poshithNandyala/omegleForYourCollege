import axios from 'axios';
import { Briefcase, BookOpen, MessagesSquare, Rocket } from 'lucide-react';

const trimTrailingSlash = (value) => value.replace(/\/+$/, '');

const resolveDefaultApiUrl = () => {
  if (typeof window === 'undefined') {
    return 'http://localhost:8001';
  }

  const protocol = window.location.protocol === 'https:' ? 'https:' : 'http:';
  return `${protocol}//${window.location.hostname}:8001`;
};

const API_URL = trimTrailingSlash(import.meta.env.REACT_APP_BACKEND_URL || resolveDefaultApiUrl());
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

const MATCH_FOUND_EVENT = 'campuslink:match_found';

// What a student is here for. Each search uses one purpose and the server
// only pairs students who chose the same one (backend MATCH_PURPOSES).
export const MATCH_PURPOSES = [
  { id: 'general', label: 'General Chat', desc: 'Make friends and talk about anything', icon: MessagesSquare },
  { id: 'study', label: 'Study Together', desc: 'Subjects, doubts and exam prep', icon: BookOpen },
  { id: 'career', label: 'Career & Placements', desc: 'Internships, interviews and career advice', icon: Briefcase },
  { id: 'projects', label: 'Projects & Startups', desc: 'Teammates for projects, hackathons and ideas', icon: Rocket },
];
export const DEFAULT_MATCH_PURPOSE = 'general';
const MATCH_PURPOSE_STORAGE_KEY = 'campuslink_match_purpose';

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

const getErrorMessage = (error, fallback) => {
  const detail = error?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && typeof detail[0]?.msg === 'string') return detail[0].msg;
  return fallback;
};

// The "Continue with Google" button redirects to Emergent's hosted OAuth,
// which only works on Emergent-provisioned deployments. Keep it hidden unless
// explicitly enabled so standalone demos never hit a broken external redirect.
// The /auth/callback route and backend /api/auth/google/callback stay intact.
export const isGoogleOAuthEnabled = () => import.meta.env.REACT_APP_ENABLE_GOOGLE_OAUTH === 'true';

export { API_URL, MATCH_POLL_INTERVAL_MS, MATCH_WAIT_TIMEOUT_MS, MATCH_FOUND_EVENT, readStoredMatchPurpose, storeMatchPurpose, SOCKET_URL, DEFAULT_ICE_SERVERS, getRtcConfig, getErrorMessage };
