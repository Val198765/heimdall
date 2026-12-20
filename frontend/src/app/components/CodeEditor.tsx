"use client";

import Editor, { type BeforeMount, type OnMount } from "@monaco-editor/react";

/** Shared Python code editor -- Monaco (the VS Code editor) instead of a plain textarea, so
 * writing strategy/weighting-script code gets real syntax highlighting, line numbers, bracket
 * matching, and multi-cursor/find-replace, matching how code actually gets written elsewhere.
 * Themed to match the terminal's fixed dark palette (see globals.css) rather than Monaco's
 * defaults. */

const THEME_NAME = "heimdall-dark";

const defineTheme: BeforeMount = (monaco) => {
  monaco.editor.defineTheme(THEME_NAME, {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "898781", fontStyle: "italic" },
      { token: "string", foreground: "c98500" },
      { token: "number", foreground: "d55181" },
      { token: "keyword", foreground: "3987e5" },
      { token: "identifier", foreground: "ffffff" },
    ],
    colors: {
      "editor.background": "#1a1a19",
      "editor.foreground": "#ffffff",
      "editor.lineHighlightBackground": "#212120",
      "editorLineNumber.foreground": "#898781",
      "editorLineNumber.activeForeground": "#c3c2b7",
      "editor.selectionBackground": "#3987e560",
      "editorCursor.foreground": "#3987e5",
      "editorIndentGuide.background": "#2c2c2a",
      "editorWidget.background": "#212120",
      "editorWidget.border": "rgba(255,255,255,0.1)",
    },
  });
};

export function CodeEditor({
  value,
  onChange,
  height = 240,
  readOnly = false,
}: {
  value: string;
  onChange: (value: string) => void;
  height?: number | string;
  readOnly?: boolean;
}) {
  const handleMount: OnMount = (editor) => {
    // Tab inserts spaces (Python-correct) instead of moving focus -- the default a plain
    // <textarea> forced everyone to work around by hand.
    editor.updateOptions({ tabSize: 4, insertSpaces: true });
  };

  return (
    <div
      className="overflow-hidden rounded border"
      title={readOnly ? "Locked: read-only while the project is frozen — code cannot be edited" : undefined}
      style={{
        borderColor: "var(--border)",
        cursor: readOnly ? "not-allowed" : undefined,
      }}
    >
      <Editor
        height={height}
        defaultLanguage="python"
        theme={THEME_NAME}
        beforeMount={defineTheme}
        onMount={handleMount}
        value={value}
        onChange={(v) => onChange(v ?? "")}
        options={{
          readOnly,
          fontSize: 12,
          fontFamily: "var(--font-mono, monospace)",
          minimap: { enabled: false },
          scrollBeyondLastLine: false,
          renderLineHighlight: "line",
          automaticLayout: true,
          padding: { top: 8, bottom: 8 },
          lineNumbersMinChars: 3,
          folding: true,
          wordWrap: "off",
          scrollbar: { alwaysConsumeMouseWheel: false },
        }}
      />
    </div>
  );
}
