import { useRef, type ChangeEvent } from 'react';
import { Button } from '@xmsthc/studio-ui';
import styles from './ImportPicker.module.css';

export interface ImportPickerProps {
  files: File[];
  onChange: (files: File[]) => void;
  disabled?: boolean;
}

export function ImportPicker({ files, onChange, disabled = false }: ImportPickerProps) {
  const folderInput = useRef<HTMLInputElement>(null);
  const zipInput = useRef<HTMLInputElement>(null);

  const pickFolder = (event: ChangeEvent<HTMLInputElement>) => {
    const picked = [...(event.currentTarget.files || [])];
    event.currentTarget.value = '';
    onChange(picked);
  };

  const pickZip = (event: ChangeEvent<HTMLInputElement>) => {
    const picked = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    onChange(picked ? [picked] : []);
  };

  return (
    <div className={styles.picker}>
      <input
        ref={folderInput}
        type="file"
        multiple
        hidden
        disabled={disabled}
        // React does not type webkitdirectory; the HTML attribute is still required by browsers.
        {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
        onChange={pickFolder}
      />
      <input
        ref={zipInput}
        type="file"
        accept=".zip"
        hidden
        disabled={disabled}
        onChange={pickZip}
      />
      <Button icon="folder" disabled={disabled} onClick={() => folderInput.current?.click()}>
        选择文件夹
      </Button>
      <Button icon="package" disabled={disabled} onClick={() => zipInput.current?.click()}>
        选择 .zip
      </Button>
      <span className={styles.summary}>
        {files.length ? `已选择 ${files.length} 个文件` : '尚未选择'}
      </span>
    </div>
  );
}
