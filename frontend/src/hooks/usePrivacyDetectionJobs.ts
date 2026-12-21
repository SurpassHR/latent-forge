import { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient, subscribeWorkspaceEvents } from '../services/apiClient';
import type { PrivacyDetectionJob, PrivacyDetectionResult } from '../types/flow';
import {
  ACTIVE_JOB_STATUSES,
  errorMessage,
  readStoredState,
  writeStoredState,
} from '../components/privacy/utils';

export function usePrivacyDetectionJobs(resetReviewState: () => void) {
  const [job, setJob] = useState<PrivacyDetectionJob | null>(null);
  const [jobLoading, setJobLoading] = useState(true);
  const [jobError, setJobError] = useState('');
  const jobIdRef = useRef<string | null>(null);

  useEffect(() => {
    jobIdRef.current = job?.id || null;
  }, [job?.id]);

  useEffect(() => {
    let cancelled = false;
    const restore = async () => {
      setJobLoading(true);
      const stored = readStoredState();
      try {
        let restored: PrivacyDetectionJob | null = null;
        if (stored.jobId) {
          try {
            const response = await apiClient.getPrivacyDetectionJob(stored.jobId);
            restored = response.job;
          } catch {
            restored = null;
          }
        }
        if (!restored) {
          const { jobs } = await apiClient.listPrivacyDetectionJobs(20);
          const chosen =
            jobs.find((item) => ACTIVE_JOB_STATUSES.has(item.status)) ||
            jobs[0] ||
            null;
          if (chosen) {
            const response = await apiClient.getPrivacyDetectionJob(chosen.id);
            restored = response.job;
          }
        }
        if (cancelled) return;
        if (restored) {
          setJob(restored);
          resetReviewState();
          jobIdRef.current = restored.id;
          writeStoredState({ jobId: restored.id });
        }
      } catch (err) {
        if (!cancelled) setJobError(errorMessage(err));
      } finally {
        if (!cancelled) setJobLoading(false);
      }
    };
    void restore();
    return () => {
      cancelled = true;
    };
  }, [resetReviewState]);

  useEffect(() => {
    writeStoredState({ jobId: job?.id || undefined });
  }, [job?.id]);

  useEffect(() => {
    if (!job || !ACTIVE_JOB_STATUSES.has(job.status)) return;
    let cancelled = false;
    const refresh = async () => {
      try {
        const response = await apiClient.getPrivacyDetectionJob(job.id);
        if (!cancelled) setJob(response.job);
      } catch (err) {
        if (!cancelled) setJobError(errorMessage(err));
      }
    };
    const timer = window.setInterval(refresh, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [job?.id, job?.status]);

  useEffect(() => {
    const unsubscribe = subscribeWorkspaceEvents((event) => {
      if (event.type === 'privacy_detection.progress') {
        const payload = event.payload as { job?: { id?: string } };
        const id = payload.job?.id;
        if (!id || id !== jobIdRef.current) return;
        apiClient
          .getPrivacyDetectionJob(id)
          .then((response) => {
            if (jobIdRef.current === id) setJob(response.job);
          })
          .catch(() => {});
      } else if (event.type === 'privacy_detection.result') {
        const payload = event.payload as {
          jobId?: string;
          result?: PrivacyDetectionResult;
        };
        const id = payload.jobId;
        const result = payload.result;
        if (!id || id !== jobIdRef.current || !result) return;
        setJob((prev) => {
          if (!prev || prev.id !== id) return prev;
          const existing = prev.results || [];
          if (existing.some((item) => item.index === result.index)) return prev;
          return {
            ...prev,
            results: [...existing, result].sort((a, b) => a.index - b.index),
          };
        });
      }
    });
    return unsubscribe;
  }, []);

  const applyJob = useCallback(
    (next: PrivacyDetectionJob) => {
      jobIdRef.current = next.id;
      setJob(next);
      resetReviewState();
      setJobError('');
      writeStoredState({ jobId: next.id });
    },
    [resetReviewState]
  );

  return { job, setJob, jobLoading, jobError, setJobError, applyJob };
}
