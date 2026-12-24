'use client';

import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/app/components/ui/button';
import { Label } from '@/app/components/ui/label';
import { LazyIcon } from '@/app/components/ui/LazyIcon';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/app/components/ui/select';

export interface TtsVoiceOption {
  name: string;
  description: string;
  is_default?: boolean;
}

type AuthedFetch = (url: string, init?: RequestInit) => Promise<Response>;

// One request per page load; every picker shares it.
let voicesRequest: Promise<TtsVoiceOption[]> | null = null;

function loadVoices(authedFetch: AuthedFetch) {
  voicesRequest ??= authedFetch('/api/call-simulation/tts/voices')
    .then(async (response) => {
      if (!response.ok) throw new Error('Unable to load voices');
      const payload = (await response.json()) as { voices?: TtsVoiceOption[] };
      return payload.voices ?? [];
    })
    .catch((error) => {
      voicesRequest = null;
      throw error;
    });
  return voicesRequest;
}

interface TtsVoicePickerProps {
  authedFetch: AuthedFetch;
  value: string;
  onChange: (voice: string) => void;
  label?: string;
  disabled?: boolean;
  id?: string;
}

/** Voice select with a "Play sample" button, for every place that generates speech. */
export function TtsVoicePicker({ authedFetch, value, onChange, label = 'Voice', disabled, id = 'tts-voice' }: TtsVoicePickerProps) {
  const [voices, setVoices] = useState<TtsVoiceOption[]>([]);
  const [playing, setPlaying] = useState<string | null>(null);
  const [loadingSample, setLoadingSample] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const sampleUrls = useRef(new Map<string, string>());

  useEffect(() => {
    let active = true;
    loadVoices(authedFetch)
      .then((list) => {
        if (!active) return;
        setVoices(list);
        if (!value && list.length > 0) {
          onChange((list.find((voice) => voice.is_default) ?? list[0]).name);
        }
      })
      .catch(() => {
        if (active) setVoices([]);
      });
    return () => {
      active = false;
    };
    // Load once; value/onChange only seed the default.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authedFetch]);

  useEffect(() => () => {
    audioRef.current?.pause();
    sampleUrls.current.forEach((url) => URL.revokeObjectURL(url));
  }, []);

  const stopSample = () => {
    audioRef.current?.pause();
    setPlaying(null);
  };

  const playSample = async () => {
    if (!value) return;
    if (playing === value) {
      stopSample();
      return;
    }
    stopSample();
    try {
      let url = sampleUrls.current.get(value);
      if (!url) {
        setLoadingSample(true);
        const response = await authedFetch(`/api/call-simulation/tts/voices/${encodeURIComponent(value)}/sample`);
        if (!response.ok) throw new Error('This voice sample could not be loaded.');
        url = URL.createObjectURL(await response.blob());
        sampleUrls.current.set(value, url);
      }
      const audio = new Audio(url);
      audio.addEventListener('ended', () => setPlaying(null));
      audioRef.current = audio;
      setPlaying(value);
      await audio.play();
    } catch (error) {
      setPlaying(null);
      toast.error(error instanceof Error ? error.message : 'This voice sample could not be played.');
    } finally {
      setLoadingSample(false);
    }
  };

  if (voices.length === 0) {
    return null;
  }

  const isPlaying = playing === value;
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <div className="flex gap-2">
        <Select
          value={value}
          onValueChange={(next) => {
            stopSample();
            onChange(next);
          }}
          disabled={disabled}
        >
          <SelectTrigger id={id} className="min-w-0 flex-1">
            <SelectValue placeholder="Select a voice" />
          </SelectTrigger>
          <SelectContent>
            {voices.map((voice) => (
              <SelectItem key={voice.name} value={voice.name}>
                {voice.name} · {voice.description}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button
          type="button"
          variant="outline"
          className="shrink-0 whitespace-nowrap"
          onClick={() => void playSample()}
          disabled={disabled || !value || loadingSample}
          aria-label={isPlaying ? `Stop ${value} sample` : `Play ${value} sample`}
        >
          <LazyIcon name={loadingSample ? 'Loader2' : isPlaying ? 'Square' : 'Play'} className={`mr-2 h-4 w-4 ${loadingSample ? 'animate-spin' : ''}`} />
          {loadingSample ? 'Loading...' : isPlaying ? 'Stop' : 'Play sample'}
        </Button>
      </div>
    </div>
  );
}
