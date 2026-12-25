import { DEFAULT_ICE_SERVERS } from './client';

// Gather ICE candidates with the given policy and report which candidate
// types appeared ('host', 'srflx', 'relay'...). Used by the network test.
const gatherIceCandidateTypes = (iceServers, policy, timeoutMs = 9000) =>
  new Promise((resolve) => {
    const foundTypes = new Set();
    let peerConnection;
    try {
      peerConnection = new RTCPeerConnection({ iceServers, iceTransportPolicy: policy });
    } catch (error) {
      console.debug('Network test peer error:', error);
      resolve(foundTypes);
      return;
    }

    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timerId);
      try {
        peerConnection.close();
      } catch (error) {
        console.debug('Network test close error:', error);
      }
      resolve(foundTypes);
    };
    const timerId = setTimeout(finish, timeoutMs);

    peerConnection.onicecandidate = (event) => {
      if (!event.candidate) {
        finish();
        return;
      }
      const match = event.candidate.candidate.match(/\btyp\s+([a-z]+)/i);
      if (match) {
        foundTypes.add(match[1]);
      }
      // Stop early once we have proof of the path we're probing for.
      if (policy === 'relay' && foundTypes.has('relay')) {
        finish();
      }
    };

    peerConnection.createDataChannel('campuslink-network-test');
    peerConnection
      .createOffer()
      .then((offer) => peerConnection.setLocalDescription(offer))
      .catch(finish);
  });

const summarizeTrack = (track) => {
  if (!track) {
    return null;
  }

  return {
    id: track.id,
    kind: track.kind,
    enabled: track.enabled,
    muted: track.muted,
    readyState: track.readyState,
    label: track.label,
  };
};

const summarizeDailyParticipant = (participant) => {
  if (!participant) {
    return null;
  }

  return {
    session_id: participant.session_id,
    user_id: participant.user_id,
    user_name: participant.user_name,
    local: participant.local,
    audio: summarizeTrack(participant?.tracks?.audio?.persistentTrack || participant?.tracks?.audio?.track || null),
    video: summarizeTrack(participant?.tracks?.video?.persistentTrack || participant?.tracks?.video?.track || null),
  };
};

const extractIceCandidateType = (candidateString) => {
  if (!candidateString) {
    return null;
  }
  const match = candidateString.match(/\btyp\s+([a-z]+)/i);
  return match?.[1] || null;
};

const summarizeIceCandidate = (candidate) => {
  if (!candidate) {
    return null;
  }

  return {
    candidateType: extractIceCandidateType(candidate.candidate),
    sdpMid: candidate.sdpMid,
    sdpMLineIndex: candidate.sdpMLineIndex,
    candidate: candidate.candidate,
  };
};

const ensureVideoPlayback = (videoElement) => {
  if (!videoElement?.play) {
    return;
  }

  const playPromise = videoElement.play();
  if (playPromise && typeof playPromise.catch === 'function') {
    playPromise.catch((error) => {
      console.debug('Video playback pending user gesture:', error);
    });
  }
};

const hashText = async (value) => {
  if (!value) {
    return null;
  }

  if (!window.crypto?.subtle || typeof TextEncoder === 'undefined') {
    return btoa(value).replace(/=/g, '').slice(0, 32);
  }

  const buffer = await window.crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
  return Array.from(new Uint8Array(buffer))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('')
    .slice(0, 32);
};

const extractPrivateSubnet = (candidateString) => {
  const matches = candidateString.match(/\b(?:\d{1,3}\.){3}\d{1,3}\b/g);
  if (!matches) {
    return null;
  }

  for (const ipAddress of matches) {
    const octets = ipAddress.split('.').map(Number);
    if (octets.length !== 4 || octets.some((octet) => Number.isNaN(octet) || octet < 0 || octet > 255)) {
      continue;
    }

    const [first, second, third] = octets;
    const isPrivate =
      first === 10 ||
      (first === 172 && second >= 16 && second <= 31) ||
      (first === 192 && second === 168);

    if (isPrivate) {
      return `${first}.${second}.${third}`;
    }
  }

  return null;
};

const extractPrivateIpv6Prefix = (candidateString) => {
  const matches = candidateString.match(/\b(?:[a-f0-9]{0,4}:){2,7}[a-f0-9]{0,4}\b/gi);
  if (!matches) {
    return null;
  }

  for (const candidate of matches) {
    const normalized = candidate.toLowerCase();
    if (normalized.startsWith('fe80:') || normalized.startsWith('fc') || normalized.startsWith('fd')) {
      return normalized.split(':').slice(0, 4).join(':');
    }
  }

  return null;
};

const extractLocalNetworkSignature = (source) => {
  if (!source) {
    return null;
  }

  const ipv4Subnet = extractPrivateSubnet(source);
  if (ipv4Subnet) {
    return ipv4Subnet;
  }

  return extractPrivateIpv6Prefix(source);
};

const deriveSameNetworkFingerprint = async () => {
  if (typeof window === 'undefined' || typeof RTCPeerConnection === 'undefined') {
    return null;
  }

  return new Promise((resolve) => {
    let settled = false;
    let detectedSubnet = null;
    const peerConnection = new RTCPeerConnection({
      iceServers: DEFAULT_ICE_SERVERS,
    });

    const finish = async (subnet) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timeoutId);
      peerConnection.onicecandidate = null;
      try {
        peerConnection.close();
      } catch (error) {
        console.debug('Network probe close error:', error);
      }

      if (!subnet) {
        resolve(null);
        return;
      }

      try {
        resolve(await hashText(`same-network:${subnet}`));
      } catch (error) {
        console.debug('Network probe hash error:', error);
        resolve(null);
      }
    };

    const timeoutId = window.setTimeout(() => {
      void finish(detectedSubnet);
    }, 3500);

    peerConnection.createDataChannel('campuslink-network-probe');
    peerConnection.onicecandidate = (event) => {
      if (!event.candidate) {
        const sdpSubnet = extractLocalNetworkSignature(peerConnection.localDescription?.sdp || '');
        if (!detectedSubnet && sdpSubnet) {
          detectedSubnet = sdpSubnet;
        }
        void finish(detectedSubnet);
        return;
      }

      const candidate = event.candidate;
      const subnet =
        extractLocalNetworkSignature(candidate.address || '') ||
        extractLocalNetworkSignature(candidate.relatedAddress || '') ||
        extractLocalNetworkSignature(candidate.candidate || '');
      if (subnet) {
        detectedSubnet = subnet;
        void finish(subnet);
      }
    };

    peerConnection
      .createOffer()
      .then((offer) => peerConnection.setLocalDescription(offer))
      .catch(() => {
        void finish(null);
      });
  });
};

export { gatherIceCandidateTypes, summarizeTrack, summarizeDailyParticipant, summarizeIceCandidate, ensureVideoPlayback, deriveSameNetworkFingerprint };
