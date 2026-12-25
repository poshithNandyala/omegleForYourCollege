import { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import axios from 'axios';
import { Phone, History, Loader2 } from 'lucide-react';
import { formatCallDuration, getMatchPurpose } from '../lib/client';

const HistoryTab = () => {
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchHistory = async () => {
      try {
        const { data } = await axios.get('/api/calls/history');
        setHistory(data.calls || []);
      } catch (e) {
        console.error('Error fetching history:', e);
      } finally {
        setLoading(false);
      }
    };
    fetchHistory();
  }, []);

  const modeLabels = {
    same_college: { label: 'Same College', color: 'bg-accent-mint' },
    same_wifi: { label: 'Same Network', color: 'bg-accent-yellow' },
    cross_college: { label: 'Cross College', color: 'bg-accent-lilac' },
    friend: { label: 'Friend Call', color: 'bg-primary/40' }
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
      <h2 className="font-heading text-3xl font-black mb-6">Call History</h2>

      {history.length === 0 ? (
        <div className="card-brutal text-center py-12">
          <History className="w-16 h-16 mx-auto mb-4 text-text-secondary" strokeWidth={2} />
          <h3 className="font-heading text-xl font-bold mb-2">No calls yet</h3>
          <p className="text-text-secondary">Your call history will appear here</p>
        </div>
      ) : (
        <div className="space-y-4">
          {history.map((call) => (
            <div key={call.call_id} className="card-brutal flex items-center justify-between">
              <div className="flex items-center gap-4">
                <div className={`w-12 h-12 ${modeLabels[call.mode]?.color || 'bg-surface'} border-2 border-border flex items-center justify-center`}>
                  <Phone strokeWidth={2.5} />
                </div>
                <div>
                  <h3 className="font-bold">{call.other_user?.name || 'Unknown'}</h3>
                  <p className="text-sm text-text-secondary">
                    {call.other_user?.college} • {modeLabels[call.mode]?.label}
                    {call.mode !== 'friend' && getMatchPurpose(call.purpose) && (
                      <> • {getMatchPurpose(call.purpose).label}</>
                    )}
                  </p>
                </div>
              </div>

              <div className="text-right">
                <p className="text-sm text-text-secondary">
                  {new Date(call.created_at).toLocaleDateString()}
                </p>
                {Number.isFinite(call.duration) && (
                  <p className="text-sm font-bold">{formatCallDuration(call.duration)}</p>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </motion.div>
  );
};

export { HistoryTab };
