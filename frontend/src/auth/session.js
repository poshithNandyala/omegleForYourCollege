import axios from 'axios';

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

export { setAuthHeader, storeAccessToken, getFreshAccessToken };
