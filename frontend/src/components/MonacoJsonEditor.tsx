import React, { useEffect, useRef, useState } from 'react';
import type * as Monaco from 'monaco-editor';
import EditorWorker from 'monaco-editor/editor/editor.worker?worker';
import JsonWorker from 'monaco-editor/languages/features/json/json.worker?worker';

const THEME_NAME = 'latent-forge-code-dark';
let workersConfigured = false;
let themeDefined = false;

function ensureMonacoWorkers(): void {
  if (workersConfigured) return;
  const scope = globalThis as typeof globalThis & {
    MonacoEnvironment?: Monaco.Environment;
  };
  scope.MonacoEnvironment = {
    ...scope.MonacoEnvironment,
    getWorker: (_workerId, label) =>
      label === 'json' ? new JsonWorker() : new EditorWorker(),
  };
  workersConfigured = true;
}

function ensureMonacoTheme(monaco: typeof Monaco): void {
  if (themeDefined) return;
  monaco.editor.defineTheme(THEME_NAME, {
    base: 'vs-dark',
    inherit: true,
    rules: [
      { token: 'string.key.json', foreground: '9ecbff' },
      { token: 'string.value.json', foreground: 'a5d6a7' },
      { token: 'number.json', foreground: 'f5c97a' },
      { token: 'keyword.json', foreground: 'c792ea' },
      { token: 'delimiter.bracket.json', foreground: '8b98a9' },
      { token: 'delimiter.colon.json', foreground: '8b98a9' },
      { token: 'delimiter.comma.json', foreground: '8b98a9' },
    ],
    colors: {
      'editor.background': '#131416',
      'editor.foreground': '#d7dce5',
      'editorLineNumber.foreground': '#5b6472',
      'editorLineNumber.activeForeground': '#a8c7fa',
      'editor.lineHighlightBackground': '#1a1d22',
      'editor.selectionBackground': '#2f4a75',
      'editor.inactiveSelectionBackground': '#26364f',
      'editorCursor.foreground': '#a8c7fa',
      'editorIndentGuide.background1': '#242830',
      'editorIndentGuide.activeBackground1': '#3c4658',
      'editorGutter.background': '#131416',
      'editorWidget.background': '#1a1d22',
      'editorWidget.border': '#2a303a',
      'editorSuggestWidget.background': '#1a1d22',
      'editorSuggestWidget.border': '#2a303a',
      'editorSuggestWidget.selectedBackground': '#29344a',
      'editorHoverWidget.background': '#1a1d22',
      'editorHoverWidget.border': '#2a303a',
      'editorError.foreground': '#f28b82',
      'editorWarning.foreground': '#fbbc04',
      'scrollbarSlider.background': '#2b3038',
      'scrollbarSlider.hoverBackground': '#3a424e',
      'scrollbarSlider.activeBackground': '#4b5565',
    },
  });
  themeDefined = true;
}

interface MonacoJsonEditorProps {
  value: string;
  onChange: (value: string) => void;
  onMarkerIssueChange?: (issue: string | null) => void;
  ariaLabel?: string;
  className?: string;
}

export const MonacoJsonEditor: React.FC<MonacoJsonEditorProps> = ({
  value,
  onChange,
  onMarkerIssueChange,
  ariaLabel = 'JSON 编辑器',
  className = '',
}) => {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const editorRef = useRef<Monaco.editor.IStandaloneCodeEditor | null>(null);
  const latestRef = useRef({
    value,
    onChange,
    onMarkerIssueChange,
    ariaLabel,
  });
  latestRef.current = { value, onChange, onMarkerIssueChange, ariaLabel };

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');

  useEffect(() => {
    let cancelled = false;
    let editor: Monaco.editor.IStandaloneCodeEditor | null = null;
    let model: Monaco.editor.ITextModel | null = null;
    let changeSub: Monaco.IDisposable | null = null;
    let markerSub: Monaco.IDisposable | null = null;

    ensureMonacoWorkers();
    setLoadError('');

    void import('monaco-editor')
      .then((monaco) => {
        if (cancelled || !hostRef.current) return;
        ensureMonacoTheme(monaco);
        monaco.json.jsonDefaults.setDiagnosticsOptions({
          validate: true,
          allowComments: false,
          trailingCommas: 'error',
          comments: 'error',
          enableSchemaRequest: false,
          schemas: [],
        });

        model = monaco.editor.createModel(
          latestRef.current.value,
          'json',
          monaco.Uri.parse(
            `inmemory://latent-forge/template-${Math.random().toString(36).slice(2)}.json`
          )
        );
        editor = monaco.editor.create(hostRef.current, {
          model,
          theme: THEME_NAME,
          ariaLabel: latestRef.current.ariaLabel,
          automaticLayout: true,
          minimap: { enabled: false },
          fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
          fontSize: 12,
          lineHeight: 20,
          tabSize: 2,
          insertSpaces: true,
          wordWrap: 'on',
          scrollBeyondLastLine: false,
          smoothScrolling: true,
          folding: true,
          glyphMargin: false,
          lineDecorationsWidth: 10,
          lineNumbersMinChars: 3,
          padding: { top: 12, bottom: 12 },
          renderLineHighlight: 'line',
          overviewRulerLanes: 0,
          hideCursorInOverviewRuler: true,
          scrollbar: {
            verticalScrollbarSize: 10,
            horizontalScrollbarSize: 10,
            useShadows: false,
          },
          fixedOverflowWidgets: true,
          contextmenu: true,
          formatOnPaste: true,
          formatOnType: true,
          quickSuggestions: { other: true, comments: false, strings: false },
          suggest: { showWords: false },
          bracketPairColorization: { enabled: true },
          guides: { indentation: true, bracketPairs: false },
        });
        editorRef.current = editor;
        setLoading(false);

        changeSub = editor.onDidChangeModelContent(() => {
          if (!editor) return;
          const next = editor.getValue();
          if (next === latestRef.current.value) return;
          latestRef.current = { ...latestRef.current, value: next };
          latestRef.current.onChange(next);
        });

        const reportMarkers = (uris: readonly Monaco.Uri[]) => {
          if (!model) return;
          const uri = model.uri.toString();
          if (!uris.some((item) => item.toString() === uri)) return;
          const markers = monaco.editor.getModelMarkers({ resource: model.uri });
          const firstError = markers.find(
            (marker) => marker.severity === monaco.MarkerSeverity.Error
          );
          latestRef.current.onMarkerIssueChange?.(
            firstError
              ? `${firstError.message}（第 ${firstError.startLineNumber} 行）`
              : null
          );
        };
        markerSub = monaco.editor.onDidChangeMarkers(reportMarkers);
        reportMarkers([model.uri]);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setLoading(false);
        setLoadError(err instanceof Error ? err.message : String(err));
      });

    return () => {
      cancelled = true;
      changeSub?.dispose();
      markerSub?.dispose();
      editorRef.current = null;
      editor?.dispose();
      model?.dispose();
    };
  }, []);

  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    if (value === editor.getValue()) return;
    const position = editor.getPosition();
    const scrollTop = editor.getScrollTop();
    editor.setValue(value);
    if (position) editor.setPosition(position);
    editor.setScrollTop(scrollTop);
  }, [value]);

  return (
    <div className={`template-monaco-shell ${className}`.trim()}>
      <div ref={hostRef} className="template-monaco-host" />
      {loading && (
        <div className="template-monaco-overlay" role="status">
          <span className="template-monaco-spinner" aria-hidden="true" />
          正在加载 Monaco 编辑器…
        </div>
      )}
      {loadError && (
        <div className="template-monaco-overlay error" role="alert">
          编辑器加载失败：{loadError}
        </div>
      )}
    </div>
  );
};
