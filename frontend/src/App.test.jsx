import fs from 'fs';
import path from 'path';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import axios from 'axios';
import App, {
  DEFAULT_MATCH_PURPOSE,
  MATCH_PURPOSES,
  formatCallDuration,
  isGoogleOAuthEnabled,
  normalizeMatchPurpose,
  readTokenExpiryMs,
} from './App';

// The stub is callable (the refresh interceptor retries via axios(config)).
vi.mock('axios', () => {
  const mockAxios = vi.fn();
  mockAxios.defaults = { headers: { common: {} } };
  mockAxios.get = vi.fn();
  mockAxios.post = vi.fn();
  mockAxios.interceptors = { response: { use: vi.fn() } };
  return { __esModule: true, default: mockAxios };
});

// The dashboard opens a Socket.IO connection; tests use an inert stand-in.
vi.mock('socket.io-client', () => {
  const mockSocket = { on: () => {}, emit: () => {}, disconnect: () => {}, connected: false };
  return { io: () => mockSocket };
});

// The session module registers its 401 -> refresh -> retry interceptor once at import.
const refreshOn401 = axios.interceptors.response.use.mock.calls[0][1];

const fakeJwt = (payload) => `h.${btoa(JSON.stringify(payload)).replace(/=+$/, '')}.s`;
const unauthorized = (url) => ({ config: { url, headers: {} }, response: { status: 401 } });

const renderAt = (route) => {
  window.history.pushState({}, '', route);
  return render(<App />);
};

beforeEach(() => {
  localStorage.clear();
  vi.stubEnv('REACT_APP_ENABLE_GOOGLE_OAUTH', undefined);
  axios.get.mockImplementation((url) => {
    if (url === '/api/auth/me') {
      return Promise.reject({ response: { status: 401, data: { detail: 'Not authenticated' } } });
    }
    if (url === '/api/stats') {
      return Promise.resolve({ data: { online_users: 3, total_users: 42, total_calls: 7 } });
    }
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  axios.post.mockResolvedValue({ data: {} });
});

afterEach(() => {
  vi.clearAllMocks();
});

describe('Campuslink branding', () => {
  test('landing page shows the Campuslink brand and live stats', async () => {
    renderAt('/');
    expect(screen.getByRole('heading', { level: 1, name: 'Campuslink' })).toBeInTheDocument();
    expect(await screen.findByText(/3 students online right now/i)).toBeInTheDocument();
    expect(screen.getByTestId('get-started-btn')).toBeInTheDocument();
    expect(axios.get).toHaveBeenCalledWith('/api/auth/me');
    expect(axios.get).toHaveBeenCalledWith('/api/stats');
  });

  test('signup page is titled "Join Campuslink"', async () => {
    renderAt('/signup');
    expect(await screen.findByRole('heading', { name: 'Join Campuslink' })).toBeInTheDocument();
  });

  test('unknown routes redirect to the Campuslink landing page', async () => {
    renderAt('/definitely-not-a-route');
    expect(await screen.findByRole('heading', { level: 1, name: 'Campuslink' })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/');
  });

  test('index.html carries the Campuslink title and description', () => {
    const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
    expect(html).toMatch(/<title>Campuslink[^<]*<\/title>/);
    expect(html).toMatch(/<meta name="description" content="Campuslink[^"]*"/);
  });

  test('package name is campuslink', () => {
    const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8'));
    expect(pkg.name).toBe('campuslink');
  });
});

describe('Google OAuth gate', () => {
  test('login page hides "Continue with Google" by default', async () => {
    renderAt('/login');
    expect(await screen.findByRole('heading', { name: 'Welcome Back' })).toBeInTheDocument();
    expect(screen.getByTestId('login-email-input')).toBeInTheDocument();
    expect(screen.getByTestId('login-password-input')).toBeInTheDocument();
    expect(screen.queryByTestId('google-login-btn')).not.toBeInTheDocument();
    expect(screen.queryByText('Continue with Google')).not.toBeInTheDocument();
  });

  test('login page shows the Google button when REACT_APP_ENABLE_GOOGLE_OAUTH=true', async () => {
    vi.stubEnv('REACT_APP_ENABLE_GOOGLE_OAUTH', 'true');
    renderAt('/login');
    expect(await screen.findByTestId('google-login-btn')).toHaveTextContent('Continue with Google');
  });

  test.each([
    [undefined, false],
    ['false', false],
    ['1', false],
    ['TRUE', false],
    ['true', true],
  ])('isGoogleOAuthEnabled() with %p -> %p', (value, expected) => {
    if (value === undefined) {
      vi.stubEnv('REACT_APP_ENABLE_GOOGLE_OAUTH', undefined);
    } else {
      vi.stubEnv('REACT_APP_ENABLE_GOOGLE_OAUTH', value);
    }
    expect(isGoogleOAuthEnabled()).toBe(expected);
  });

  test('the /auth/callback route stays wired to the backend Google callback', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    axios.post.mockRejectedValueOnce({ response: { data: { detail: 'Invalid session' } } });
    window.history.pushState({}, '', '/auth/callback#session_id=test-session');
    render(<App />);
    await waitFor(() =>
      expect(axios.post).toHaveBeenCalledWith(
        expect.stringMatching(/\/api\/auth\/google\/callback$/),
        expect.objectContaining({ session_id: 'test-session' }),
      ),
    );
    // A rejected session falls back to the login page.
    await waitFor(() => expect(window.location.pathname).toBe('/login'));
    consoleError.mockRestore();
  });
});


describe('session refresh', () => {
  test('readTokenExpiryMs decodes the JWT exp claim and tolerates garbage', () => {
    expect(readTokenExpiryMs(fakeJwt({ exp: 1700000000 }))).toBe(1700000000 * 1000);
    expect(readTokenExpiryMs('not-a-jwt')).toBe(0);
  });

  test('a 401 refreshes once, stores the new token and retries the request', async () => {
    axios.post.mockResolvedValueOnce({ data: { access_token: 'fresh-token' } });
    axios.mockResolvedValueOnce({ data: { ok: true } });

    const result = await refreshOn401(unauthorized('/api/friends'));

    expect(axios.post).toHaveBeenCalledWith('/api/auth/refresh', null, { skipAuthRefresh: true });
    expect(localStorage.getItem('access_token')).toBe('fresh-token');
    expect(axios.defaults.headers.common.Authorization).toBe('Bearer fresh-token');
    expect(axios).toHaveBeenCalledWith(expect.objectContaining({
      url: '/api/friends',
      retriedAfterRefresh: true,
      headers: { Authorization: 'Bearer fresh-token' },
    }));
    expect(result).toEqual({ data: { ok: true } });
  });

  test('concurrent 401s share a single refresh request', async () => {
    let resolveRefresh;
    axios.post.mockReturnValueOnce(new Promise((resolve) => { resolveRefresh = resolve; }));
    axios.mockResolvedValue({ data: {} });

    const first = refreshOn401(unauthorized('/api/friends'));
    const second = refreshOn401(unauthorized('/api/calls/history'));
    resolveRefresh({ data: { access_token: 'shared' } });
    await Promise.all([first, second]);

    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(axios).toHaveBeenCalledTimes(2);
  });

  test('auth endpoints and already-retried requests are never refreshed', async () => {
    const loginFailure = unauthorized('/api/auth/login');
    await expect(refreshOn401(loginFailure)).rejects.toBe(loginFailure);
    const retried = { config: { url: '/api/friends', retriedAfterRefresh: true }, response: { status: 401 } };
    await expect(refreshOn401(retried)).rejects.toBe(retried);
    expect(axios.post).not.toHaveBeenCalled();
  });

  test('when the refresh fails the original 401 is returned to the caller', async () => {
    const other = unauthorized('/api/users/profile');
    axios.post.mockRejectedValueOnce({ response: { status: 401 } });
    await expect(refreshOn401(other)).rejects.toBe(other);
    expect(axios).not.toHaveBeenCalled();
  });
});

describe('call history duration', () => {
  it('formats the server-recorded seconds instead of rendering a bare number', () => {
    expect(formatCallDuration(0)).toBe('0 s');
    expect(formatCallDuration(42)).toBe('42 s');
    expect(formatCallDuration(60)).toBe('1 min');
    expect(formatCallDuration(185)).toBe('3 min 5 s');
  });
});

describe('forgot password flow', () => {
  test('navigates from login through reset-code send and password reset cleanly', async () => {
    axios.post
      .mockResolvedValueOnce({
        data: { message: 'If an account exists for this college email, a 6-digit reset code has been sent.' },
      })
      .mockResolvedValueOnce({
        data: { message: 'Password reset successfully. Sign in with your new password.' },
      });

    renderAt('/login');
    await screen.findByRole('heading', { name: 'Welcome Back' });

    fireEvent.change(screen.getByTestId('login-email-input'), {
      target: { value: 'asha@iiitl.ac.in' },
    });
    fireEvent.click(screen.getByTestId('forgot-password-link'));

    expect(await screen.findByRole('heading', { name: 'Reset Password' })).toBeInTheDocument();
    expect(screen.getByTestId('forgot-email-input')).toHaveValue('asha@iiitl.ac.in');

    fireEvent.click(screen.getByTestId('forgot-send-code-btn'));

    await waitFor(() =>
      expect(axios.post).toHaveBeenCalledWith(
        expect.stringMatching(/\/api\/auth\/forgot-password$/),
        { email: 'asha@iiitl.ac.in' },
      ),
    );
    expect(await screen.findByRole('heading', { name: 'Set New Password' })).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('reset-otp-input'), { target: { value: '12ab3456' } });
    expect(screen.getByTestId('reset-otp-input')).toHaveValue('123456');
    fireEvent.change(screen.getByTestId('reset-password-input'), { target: { value: 'NewSecret1!' } });
    fireEvent.change(screen.getByTestId('reset-confirm-password-input'), { target: { value: 'Different1!' } });
    fireEvent.click(screen.getByTestId('reset-submit-btn'));

    expect(await screen.findByTestId('reset-error')).toHaveTextContent('Passwords do not match.');
    expect(axios.post).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByTestId('reset-confirm-password-input'), { target: { value: 'NewSecret1!' } });
    fireEvent.click(screen.getByTestId('reset-submit-btn'));

    await waitFor(() =>
      expect(axios.post).toHaveBeenCalledWith(
        expect.stringMatching(/\/api\/auth\/reset-password$/),
        { email: 'asha@iiitl.ac.in', otp: '123456', new_password: 'NewSecret1!' },
      ),
    );

    expect(await screen.findByRole('heading', { name: 'Welcome Back' })).toBeInTheDocument();
    expect(screen.getByTestId('login-notice')).toHaveTextContent(
      'Password reset successfully. Sign in with your new password.',
    );
  });

  test('/forgot-password route supports resending code and returning to login with notice', async () => {
    axios.post
      .mockResolvedValueOnce({ data: { message: 'Code sent.' } })
      .mockResolvedValueOnce({ data: { message: 'Code resent.' } })
      .mockResolvedValueOnce({ data: { message: 'Password updated!' } });

    renderAt('/forgot-password');
    expect(await screen.findByRole('heading', { name: 'Reset Password' })).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('forgot-email-input'), {
      target: { value: 'rohit@iiitl.ac.in' },
    });
    fireEvent.click(screen.getByTestId('forgot-send-code-btn'));

    expect(await screen.findByRole('heading', { name: 'Set New Password' })).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('resend-reset-code-btn'));
    await waitFor(() => expect(axios.post).toHaveBeenCalledTimes(2));
    expect(await screen.findByTestId('reset-notice')).toHaveTextContent('Code resent.');

    fireEvent.change(screen.getByTestId('reset-otp-input'), { target: { value: '654321' } });
    fireEvent.change(screen.getByTestId('reset-password-input'), { target: { value: 'Updated123!' } });
    fireEvent.change(screen.getByTestId('reset-confirm-password-input'), { target: { value: 'Updated123!' } });
    fireEvent.click(screen.getByTestId('reset-submit-btn'));

    await waitFor(() => expect(window.location.pathname).toBe('/login'));
    expect(await screen.findByTestId('login-notice')).toHaveTextContent('Password updated!');
  });

  test('401 responses on forgot/reset password endpoints do not trigger session refresh', async () => {
    const forgotErr = unauthorized('/api/auth/forgot-password');
    const resetErr = unauthorized('/api/auth/reset-password');
    await expect(refreshOn401(forgotErr)).rejects.toBe(forgotErr);
    await expect(refreshOn401(resetErr)).rejects.toBe(resetErr);
    expect(axios.post).not.toHaveBeenCalled();
  });
});

describe('match purposes', () => {
  const signedInUser = { user_id: 'user_a', name: 'Asha Verma', college: 'IIIT Lucknow' };

  const renderSignedIn = () => {
    const signedOutGet = axios.get.getMockImplementation();
    axios.get.mockImplementation((url) => (
      url === '/api/auth/me' ? Promise.resolve({ data: signedInUser }) : signedOutGet(url)
    ));
    return renderAt('/dashboard');
  };

  test('purpose ids match the backend list and unknown values fall back to general', () => {
    expect(MATCH_PURPOSES.map((option) => option.id)).toEqual(['general', 'study', 'career', 'projects']);
    expect(DEFAULT_MATCH_PURPOSE).toBe('general');
    expect(normalizeMatchPurpose('career')).toBe('career');
    expect(normalizeMatchPurpose('dating')).toBe('general');
    expect(normalizeMatchPurpose(undefined)).toBe('general');
  });

  test('the Connect tab asks for a purpose and sends it with the match request', async () => {
    axios.post.mockImplementation((url) => Promise.resolve({
      data: url === '/api/match/find' ? { status: 'waiting' } : {},
    }));
    renderSignedIn();

    const group = await screen.findByRole('radiogroup', { name: 'What are you here for?' });
    const options = within(group).getAllByRole('radio');
    expect(options).toHaveLength(4);
    expect(within(group).getByRole('radio', { name: /General Chat/ })).toHaveAttribute('aria-checked', 'true');

    fireEvent.click(within(group).getByRole('radio', { name: /Study Together/ }));
    expect(within(group).getByRole('radio', { name: /Study Together/ })).toHaveAttribute('aria-checked', 'true');
    expect(within(group).getByRole('radio', { name: /General Chat/ })).toHaveAttribute('aria-checked', 'false');
    expect(localStorage.getItem('campuslink_match_purpose')).toBe('study');

    fireEvent.click(screen.getByTestId('connect-cross_college'));
    await waitFor(() => expect(axios.post).toHaveBeenCalledWith(
      '/api/match/find',
      { mode: 'cross_college', purpose: 'study' },
    ));
    expect(await screen.findByTestId('matching-purpose')).toHaveTextContent('Study Together');
  });

  test('the last purpose is remembered and arrow keys move the choice', async () => {
    localStorage.setItem('campuslink_match_purpose', 'career');
    renderSignedIn();

    const career = await screen.findByRole('radio', { name: /Career & Placements/ });
    expect(career).toHaveAttribute('aria-checked', 'true');
    expect(career).toHaveAttribute('tabindex', '0');

    fireEvent.keyDown(career, { key: 'ArrowRight' });
    const projects = screen.getByRole('radio', { name: /Projects & Startups/ });
    expect(projects).toHaveAttribute('aria-checked', 'true');
    expect(projects).toHaveFocus();
    expect(localStorage.getItem('campuslink_match_purpose')).toBe('projects');
  });

  test('a stored value that is not a purpose falls back to General Chat', async () => {
    localStorage.setItem('campuslink_match_purpose', 'dating');
    renderSignedIn();
    expect(await screen.findByRole('radio', { name: /General Chat/ })).toHaveAttribute('aria-checked', 'true');
  });
});

test('signup submits the verification proof and shows validation errors as text', async () => {
  renderAt('/signup');
  axios.post.mockResolvedValueOnce({ data: {} })
    .mockResolvedValueOnce({ data: { verification_token: 'proof' } })
    .mockRejectedValueOnce({ response: { data: { detail: [{ msg: 'Invalid name' }] } } });
  const fill = async (id, value) => fireEvent.change(await screen.findByTestId(id), { target: { value } });
  const click = async (id) => fireEvent.click(await screen.findByTestId(id));
  await fill('signup-email-input', 'student@iiitl.ac.in');
  await click('send-otp-btn');
  await fill('otp-input', '123456');
  await click('verify-otp-btn');
  await fill('signup-name-input', 'Test User');
  await fill('signup-password-input', 'demo-password');
  await click('continue-interests-btn');
  await click('looking-for-networking');
  await click('complete-signup-btn');
  expect(await screen.findByText('Invalid name')).toBeInTheDocument();
  expect(axios.post).toHaveBeenLastCalledWith(expect.stringMatching('auth/register$'),
    expect.objectContaining({ verification_token: 'proof' }));
});
