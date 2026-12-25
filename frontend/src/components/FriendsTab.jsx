import { useState, useEffect, useCallback } from 'react';
import { motion } from 'framer-motion';
import axios from 'axios';
import { Users, Video, MessageSquare, X, Loader2 } from 'lucide-react';
import { getErrorMessage } from '../lib/client';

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

export { FriendsTab };
