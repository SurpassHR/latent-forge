import { useEffect, useState, type SyntheticEvent } from 'react';

export type ImageSize = [number, number];

/** Use manifest dimensions when known; otherwise read the decoded image. */
export function useImageSize(
  src: string,
  width?: number | null,
  height?: number | null,
) {
  const known = width && height ? [width, height] as ImageSize : null;
  const [size, setSize] = useState<ImageSize | null>(known);

  useEffect(() => {
    setSize(width && height ? [width, height] : null);
  }, [src, width, height]);

  const onLoad = (event: SyntheticEvent<HTMLImageElement>) => {
    const image = event.currentTarget;
    if (image.naturalWidth && image.naturalHeight) {
      setSize([image.naturalWidth, image.naturalHeight]);
    }
  };

  const onVideoMetadata = (event: SyntheticEvent<HTMLVideoElement>) => {
    const video = event.currentTarget;
    if (video.videoWidth && video.videoHeight) {
      setSize([video.videoWidth, video.videoHeight]);
    }
  };

  return { size, onLoad, onVideoMetadata };
}

export function formatResolution(size: ImageSize | null | undefined): string {
  return size ? `${size[0]} × ${size[1]} px` : '分辨率未知';
}
