import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import axios from 'axios';
import { Users, Heart, Briefcase, BookOpen, Loader2 } from 'lucide-react';
import { API_URL, getErrorMessage } from '../lib/client';
import { useAuth } from '../auth/AuthProvider';

const SignupPage = () => {
  const [verificationToken, setVerificationToken] = useState("");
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
      setError(getErrorMessage(err, 'Failed to send OTP'));
    } finally {
      setLoading(false);
    }
  };

  const verifyOtp = async () => {
    setError('');
    setLoading(true);
    try {
      const { data } = await axios.post(`${API_URL}/api/auth/verify-otp`, { email, otp });
      if (!data.verification_token) {
        setError('Verification failed. Request another code.');
        return;
      }
      setVerificationToken(data.verification_token);
      setStep(3);
    } catch (err) {
      setError(getErrorMessage(err, 'Invalid OTP'));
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
        verification_token: verificationToken,
        password,
        name,
        interests,
        looking_for: lookingFor,
      });
      login(data.user, data.access_token);
      navigate('/dashboard');
    } catch (err) {
      setError(getErrorMessage(err, 'Registration failed'));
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
                <h1 className="font-heading text-3xl font-black mb-2">Join Campuslink</h1>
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
                  disabled={name.trim().length < 2 || password.trim().length < 6}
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
                <button type="button" className="mt-3 underline" disabled={loading}
                  onClick={() => { setError(''); setStep(3); }}>Edit details</button>
                <button type="button" className="mt-3 ml-4 underline" disabled={loading}
                  onClick={() => { setError(''); setOtp(''); setVerificationToken(''); setStep(1); }}>
                  Verify email again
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

export { SignupPage };
