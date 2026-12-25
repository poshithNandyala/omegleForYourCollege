import React, { useState, useEffect, useCallback } from 'react';
import { motion } from 'framer-motion';
import axios from 'axios';
import { BookOpen, Users, Briefcase, Heart, ShieldAlert, Loader2, Check, LogOut } from 'lucide-react';

// Profile Tab
export default function ProfileTab({ user, logout, checkAuth, getErrorMessage }) {
  const [name, setName] = useState(user?.name || '');
  const [bio, setBio] = useState(user?.bio || '');
  const [interests, setInterests] = useState(user?.interests || []);
  const [lookingFor, setLookingFor] = useState(user?.looking_for || []);
  const [uploading, setUploading] = useState(false);
  const [picture, setPicture] = useState(user?.picture);

  const uploadPhoto = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      setSaveError('Choose a photo up to 5 MB.');
      return;
    }
    setUploading(true);
    setSaveError('');
    try {
      const form = new FormData();
      form.append('photo', file);
      const { data } = await axios.post('/api/users/profile/photo', form);
      setPicture(data.picture);
    } catch (error) {
      setSaveError(getErrorMessage(error, 'Could not upload your photo.'));
    } finally {
      setUploading(false);
    }
  };

  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [blockedUsers, setBlockedUsers] = useState([]);
  const [loadingBlocks, setLoadingBlocks] = useState(true);
  const [blocksError, setBlocksError] = useState('');
  const [unblockingUserId, setUnblockingUserId] = useState('');

  const interestOptions = ['Coding', 'Design', 'Business', 'Music', 'Sports', 'Art', 'Gaming', 'Reading', 'Travel', 'Fitness'];
  const lookingForOptions = [
    { id: 'study_buddy', label: 'Study Buddy', icon: BookOpen },
    { id: 'networking', label: 'Networking', icon: Users },
    { id: 'cofounder', label: 'Co-founder', icon: Briefcase },
    { id: 'love', label: 'Love', icon: Heart },
  ];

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

  const loadBlockedUsers = useCallback(async () => {
    setLoadingBlocks(true);
    setBlocksError('');
    try {
      const { data } = await axios.get('/api/safety/blocks');
      setBlockedUsers(data.blocked_users || []);
    } catch (error) {
      setBlocksError(getErrorMessage(error, 'Could not load blocked users.'));
    } finally {
      setLoadingBlocks(false);
    }
  }, [getErrorMessage]);

  useEffect(() => {
    setName(user?.name || '');
    setBio(user?.bio || '');
    setInterests(user?.interests || []);
    setLookingFor(user?.looking_for || []);
  }, [user]);

  useEffect(() => {
    loadBlockedUsers();
  }, [loadBlockedUsers]);

  const saveProfile = async () => {
    setSaving(true);
    setSaveError('');
    try {
      await axios.put('/api/users/profile', {
        name,
        bio,
        interests,
        looking_for: lookingFor,
      });
      await checkAuth();
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (error) {
      console.error('Save error:', error);
      setSaveError(getErrorMessage(error, 'Could not save your profile.'));
    } finally {
      setSaving(false);
    }
  };

  const unblockUser = async (targetUserId) => {
    setUnblockingUserId(targetUserId);
    setBlocksError('');
    try {
      await axios.delete(`/api/safety/block/${targetUserId}`);
      await loadBlockedUsers();
    } catch (error) {
      setBlocksError(getErrorMessage(error, 'Could not unblock this user.'));
    } finally {
      setUnblockingUserId('');
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -20 }}
    >
      <h2 className="font-heading text-3xl font-black mb-6">Your Profile</h2>

      {saveError && (
        <div className="bg-red-100 border-2 border-red-500 p-4 mb-6 text-red-700">
          {saveError}
        </div>
      )}

      <div className="grid lg:grid-cols-2 gap-6">
        <div className="card-brutal">
          <h3 className="font-heading text-xl font-bold mb-4">Basic Info</h3>

          <div className="space-y-4">
            <div>
              {picture && <img src={picture} alt="Profile" className="h-20 w-20 rounded-full object-cover mb-2" />}
              <label className="block font-bold">
                {uploading ? 'Uploading...' : 'Profile photo'}
                <input type="file" accept="image/jpeg,image/png,image/webp" disabled={saving || uploading}
                  onChange={uploadPhoto} className="block w-full text-sm my-2" />
              </label>
              <p className="text-sm">JPEG, PNG or WebP up to 5 MB. Uploads immediately and is visible on your profile.</p>
            </div>
            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">Name</label>
              <input
                data-testid="profile-name-input"
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="input-brutal"
              />
            </div>

            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">Email</label>
              <input
                type="email"
                value={user?.email}
                disabled
                className="input-brutal bg-gray-100"
              />
            </div>

            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">College</label>
              <input
                type="text"
                value={user?.college}
                disabled
                className="input-brutal bg-gray-100"
              />
            </div>

            <div>
              <label className="text-xs font-bold uppercase tracking-widest mb-2 block">Bio</label>
              <textarea
                data-testid="profile-bio-input"
                value={bio}
                onChange={(e) => setBio(e.target.value)}
                className="input-brutal min-h-[100px]"
                placeholder="Tell others about yourself..."
              />
            </div>
          </div>
        </div>

        <div className="space-y-6">
          <div className="card-brutal">
            <h3 className="font-heading text-xl font-bold mb-4">Looking For</h3>
            <div className="grid grid-cols-2 gap-3">
              {lookingForOptions.map((opt) => (
                <button
                  key={opt.id}
                  data-testid={`profile-looking-${opt.id}`}
                  onClick={() => toggleLookingFor(opt.id)}
                  className={`p-4 border-2 border-border flex items-center gap-3 transition-all
                    ${lookingFor.includes(opt.id) ? 'bg-primary shadow-brutal' : 'bg-surface hover:shadow-brutal'}`}
                >
                  <opt.icon strokeWidth={2.5} className="w-5 h-5" />
                  <span className="font-bold text-sm">{opt.label}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="card-brutal">
            <h3 className="font-heading text-xl font-bold mb-4">Interests</h3>
            <div className="flex flex-wrap gap-2">
              {interestOptions.map((interest) => (
                <button
                  key={interest}
                  data-testid={`profile-interest-${interest.toLowerCase()}`}
                  onClick={() => toggleInterest(interest)}
                  className={`px-4 py-2 border-2 border-border text-sm font-bold transition-all
                    ${interests.includes(interest) ? 'bg-secondary text-white shadow-brutal' : 'bg-surface'}`}
                >
                  {interest}
                </button>
              ))}
            </div>
          </div>

          <div className="card-brutal">
            <div className="flex items-center gap-3 mb-4">
              <ShieldAlert className="w-6 h-6" strokeWidth={2.5} />
              <h3 className="font-heading text-xl font-bold">Safety</h3>
            </div>

            {blocksError && (
              <div className="bg-red-100 border-2 border-red-500 p-3 mb-4 text-red-700 text-sm">
                {blocksError}
              </div>
            )}

            {loadingBlocks ? (
              <div className="flex justify-center py-6">
                <Loader2 className="w-6 h-6 animate-spin text-primary" />
              </div>
            ) : blockedUsers.length === 0 ? (
              <p className="text-text-secondary text-sm">You have not blocked anyone.</p>
            ) : (
              <div className="space-y-3">
                {blockedUsers.map((blockedUser) => (
                  <div key={blockedUser.user_id} className="border-2 border-border p-3 bg-background">
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <div>
                        <p className="font-bold">{blockedUser.name}</p>
                        <p className="text-sm text-text-secondary">{blockedUser.college}</p>
                      </div>
                      <button
                        onClick={() => unblockUser(blockedUser.user_id)}
                        disabled={unblockingUserId === blockedUser.user_id}
                        className="btn-brutal bg-surface w-full justify-center !py-2 sm:w-auto"
                      >
                        {unblockingUserId === blockedUser.user_id ? 'Removing...' : 'Unblock'}
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <p className="mt-4 text-sm text-text-secondary">
              Reports auto-block users and stop future matches, chats, and calls from your account.
            </p>
          </div>
        </div>
      </div>

      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:gap-4">
        <button
          data-testid="save-profile-btn"
          onClick={saveProfile}
          disabled={saving || uploading}
          className="btn-primary w-full justify-center sm:w-auto"
        >
          {saving ? (
            <Loader2 className="animate-spin mr-2" />
          ) : saved ? (
            <Check className="mr-2" strokeWidth={2.5} />
          ) : null}
          {saved ? 'Saved!' : 'Save Changes'}
        </button>

        <button
          data-testid="logout-profile-btn"
          onClick={logout}
          className="btn-brutal bg-red-100 text-red-700 w-full justify-center sm:w-auto"
        >
          <LogOut className="mr-2 inline" strokeWidth={2.5} />
          Logout
        </button>
      </div>
    </motion.div>
  );
}
