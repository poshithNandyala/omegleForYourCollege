import { useState, useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { motion } from 'framer-motion';
import axios from 'axios';
import { Loader2, ArrowLeft, Eye, EyeOff } from 'lucide-react';
import { API_URL, isGoogleOAuthEnabled } from '../lib/client';
import { useAuth } from '../auth/AuthProvider';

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

export { LoginPage };
