// Re-encodes a video in the browser (WebCodecs via mediabunny) so it fits under an upload size limit.
// The server is not used: the backend has no ffmpeg and too little CPU to transcode.

const AUDIO_BITRATE = 96_000
const MAX_VIDEO_BITRATE = 2_500_000
const MIN_VIDEO_BITRATE = 250_000
const MAX_WIDTH = 1280
const SIZE_HEADROOM = 0.9 // container overhead and encoder overshoot

/** Video bitrate that keeps `durationSeconds` of video plus audio under `maxBytes`, or null if impossible. */
export function pickVideoBitrate(maxBytes: number, durationSeconds: number) {
  if (!(durationSeconds > 0)) return null
  const totalBitrate = (maxBytes * 8 * SIZE_HEADROOM) / durationSeconds
  const videoBitrate = Math.min(MAX_VIDEO_BITRATE, Math.floor(totalBitrate - AUDIO_BITRATE))
  return videoBitrate >= MIN_VIDEO_BITRATE ? videoBitrate : null
}

export async function compressVideoToFit(
  file: File,
  maxBytes: number,
  onProgress?: (fraction: number) => void,
): Promise<File> {
  const { Input, Output, Conversion, ALL_FORMATS, BlobSource, BufferTarget, Mp4OutputFormat } = await import('mediabunny')

  if (typeof VideoEncoder === 'undefined') {
    throw new Error('This browser cannot compress video. Use the latest Chrome or Edge, or compress the file before uploading.')
  }

  const input = new Input({ source: new BlobSource(file), formats: ALL_FORMATS })
  const videoTrack = await input.getPrimaryVideoTrack()
  if (!videoTrack) {
    throw new Error('No video track was found in this file.')
  }

  const duration = await input.computeDuration()
  // Already lighter than what we would encode: re-encoding can only make it bigger.
  if (file.size <= maxBytes && duration > 0 && (file.size * 8) / duration <= MAX_VIDEO_BITRATE + AUDIO_BITRATE) {
    return file
  }
  const videoBitrate = pickVideoBitrate(maxBytes, duration)
  if (!videoBitrate) {
    throw new Error('This video is too long to fit under the upload limit. Split it into shorter clips.')
  }

  const target = new BufferTarget()
  const output = new Output({ format: new Mp4OutputFormat({ fastStart: 'in-memory' }), target })
  const conversion = await Conversion.init({
    input,
    output,
    video: {
      codec: 'avc',
      bitrate: videoBitrate,
      ...(videoTrack.displayWidth > MAX_WIDTH ? { width: MAX_WIDTH } : {}),
      forceTranscode: true,
    },
    audio: { bitrate: AUDIO_BITRATE },
  })
  if (!conversion.isValid || conversion.discardedTracks.some(({ track }) => track.type === 'audio')) {
    throw new Error('This video format cannot be compressed in the browser. Convert it to MP4 first.')
  }
  if (onProgress) {
    conversion.onProgress = (progress) => onProgress(progress)
  }
  await conversion.execute()

  if (!target.buffer || target.buffer.byteLength > maxBytes) {
    throw new Error('The compressed video is still over the upload limit. Split it into shorter clips.')
  }

  const baseName = file.name.replace(/\.[^.]+$/, '') || 'video'
  return new File([target.buffer], `${baseName}.mp4`, { type: 'video/mp4' })
}
