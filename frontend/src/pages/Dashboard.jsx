import ProfileTab from '../components/ProfileTab';
import { useState, useEffect, useRef, useCallback } from 'react';
import { AnimatePresence } from 'framer-motion';
import { io } from 'socket.io-client';
import axios from 'axios';
import { Users, Video, History, Settings, LogOut } from 'lucide-react';
import { API_URL, MATCH_FOUND_EVENT, SOCKET_URL, getErrorMessage } from '../lib/client';
import { getFreshAccessToken } from '../auth/session';
import { useAuth } from '../auth/AuthProvider';
import { ConnectTab } from '../components/ConnectTab';
import { VideoCall } from '../components/VideoCall';
import { FriendsTab } from '../components/FriendsTab';
import { HistoryTab } from '../components/HistoryTab';

const Dashboard = () => {
  const { user, logout, checkAuth } = useAuth();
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
            <h1 className="font-heading text-2xl font-black">Campuslink</h1>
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
          <h1 className="font-heading text-xl font-black sm:text-2xl">Campuslink</h1>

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
          {activeTab === 'profile' && <ProfileTab key="profile" user={user} logout={logout} checkAuth={checkAuth} getErrorMessage={getErrorMessage} />}
        </AnimatePresence>
      </div>
    </div>
  );
};

export { Dashboard };
