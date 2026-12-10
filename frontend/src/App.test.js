import fs from 'fs';
import path from 'path';
import { render, screen, waitFor } from '@testing-library/react';
import axios from 'axios';
import App, { isGoogleOAuthEnabled } from './App';

// axios 1.x ships ESM that Jest 27 (react-scripts 5) cannot parse, and these
// smoke tests must never touch a real backend, so replace it with a stub.
jest.mock('axios', () => {
  const mockAxios = {
    defaults: { headers: { common: {} } },
    get: jest.fn(),
    post: jest.fn(),
  };
  return { __esModule: true, default: mockAxios, ...mockAxios };
});

const renderAt = (route) => {
  window.history.pushState({}, '', route);
  return render(<App />);
};

beforeEach(() => {
  localStorage.clear();
  delete process.env.REACT_APP_ENABLE_GOOGLE_OAUTH;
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
  jest.clearAllMocks();
});

describe('Rubaru branding', () => {
  test('landing page shows the Rubaru brand and live stats, never CampusLink', async () => {
    renderAt('/');
    expect(screen.getByRole('heading', { level: 1, name: 'Rubaru' })).toBeInTheDocument();
    expect(await screen.findByText(/3 students online right now/i)).toBeInTheDocument();
    expect(screen.getByTestId('get-started-btn')).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/campuslink/i);
    expect(axios.get).toHaveBeenCalledWith('/api/auth/me');
    expect(axios.get).toHaveBeenCalledWith('/api/stats');
  });

  test('signup page is titled "Join Rubaru"', async () => {
    renderAt('/signup');
    expect(await screen.findByRole('heading', { name: 'Join Rubaru' })).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/campuslink/i);
  });

  test('unknown routes redirect to the Rubaru landing page', async () => {
    renderAt('/definitely-not-a-route');
    expect(await screen.findByRole('heading', { level: 1, name: 'Rubaru' })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/');
  });

  test('public/index.html carries the Rubaru title and description', () => {
    const html = fs.readFileSync(path.join(__dirname, '..', 'public', 'index.html'), 'utf8');
    expect(html).toMatch(/<title>Rubaru[^<]*<\/title>/);
    expect(html).toMatch(/<meta name="description" content="Rubaru[^"]*"/);
    expect(html).not.toMatch(/campuslink/i);
  });

  test('package name is rubaru', () => {
    const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8'));
    expect(pkg.name).toBe('rubaru');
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
    process.env.REACT_APP_ENABLE_GOOGLE_OAUTH = 'true';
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
      delete process.env.REACT_APP_ENABLE_GOOGLE_OAUTH;
    } else {
      process.env.REACT_APP_ENABLE_GOOGLE_OAUTH = value;
    }
    expect(isGoogleOAuthEnabled()).toBe(expected);
  });

  test('the /auth/callback route stays wired to the backend Google callback', async () => {
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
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
