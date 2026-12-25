import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import axios from 'axios';
import { Users, Video, PhoneOff, Mic, MessageSquare, Wifi, Building2, Globe, Heart, Briefcase, BookOpen, Check, ChevronRight, ShieldAlert, SkipForward, ScreenShare } from 'lucide-react';
import { useAuth } from '../auth/AuthProvider';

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
        <h1 className="font-heading text-2xl font-black">Campuslink</h1>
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

export { LandingPage };
