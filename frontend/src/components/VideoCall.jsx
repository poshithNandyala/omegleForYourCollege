import { useState, useEffect, useRef, useCallback } from 'react';
import { motion } from 'framer-motion';
import { io } from 'socket.io-client';
import axios from 'axios';
import { Video, PhoneOff, Mic, MicOff, VideoOff, MessageSquare, UserPlus, Sparkles, Send, X, Ban, Flag, Bell, Radio, SkipForward, ScreenShare, ScreenShareOff, Activity } from 'lucide-react';
import { getMatchPurpose, SOCKET_URL, getRtcConfig, getErrorMessage } from '../lib/client';
import { summarizeTrack, summarizeDailyParticipant, summarizeIceCandidate, ensureVideoPlayback } from '../lib/rtc';
import { getFreshAccessToken } from '../auth/session';
import { useAuth } from '../auth/AuthProvider';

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
    console.log(`[CampuslinkCall ${callId}] ${stage}`, payload);
    if (typeof window !== 'undefined') {
      window.__campuslinkCallDebug = payload;
      if (!Array.isArray(window.__campuslinkCallLog)) {
        window.__campuslinkCallLog = [];
      }
      window.__campuslinkCallLog.push(payload);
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

export { VideoCall };
