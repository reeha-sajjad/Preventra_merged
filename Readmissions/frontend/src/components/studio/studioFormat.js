// Shared constants and formatting for the Model Studio components. Kept out of
// the component files so React fast refresh can hot-swap those cleanly.

export const TARGET_LABELS = {
  discharge: 'Risk at discharge',
  weekly: 'Weekly monitoring',
};

// Written or proposed by the AI model. Models saved before other providers
// were possible say 'gemini'; newer ones say 'ai'.
export const isAi = (source) => source === 'ai' || source === 'gemini';

// A model named for a screen: its own name, or "the built-in model" when it is not in the list.
export const modelRef = (id, models = []) => models.find((m) => m.model_id === id)?.name
  || (String(id || '').startsWith('builtin-') ? 'the built-in model' : id);

export const fmt = (v, digits = 3) => (v == null || Number.isNaN(v) ? '—' : Number(v).toFixed(digits));
export const pct = (v, digits = 1) => (v == null ? '—' : `${(Number(v) * 100).toFixed(digits)}%`);

export function download(text, filename, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
