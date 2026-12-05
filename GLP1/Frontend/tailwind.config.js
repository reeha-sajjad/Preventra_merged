/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        display: ['Sora', 'Arial', 'Helvetica', 'sans-serif'],
        body: ['IBM Plex Sans', 'Arial', 'Helvetica', 'sans-serif'],
        // DESIGN.md: numbers keep the text face; tabular figures come from preventra-tokens.css.
        mono: ['IBM Plex Sans', 'Arial', 'Helvetica', 'sans-serif'],
      },
      colors: {
        // Mapped onto the shared tokens (src/styles/preventra-tokens.css). No opacity modifiers are used on these.
        primary: { DEFAULT: 'var(--p-info)', light: '#2E6DB4', dark: 'var(--p-ink)' },
        surface: 'var(--p-surface)',
        canvas: 'var(--p-canvas)',
        border: 'var(--p-line)',
        muted: 'var(--p-muted)',
      },
      animation: {
        'fade-up': 'fadeUp 0.4s ease both',
        'fade-in': 'fadeIn 0.3s ease both',
        'slide-in': 'slideIn 0.35s ease both',
      },
      keyframes: {
        fadeUp: { '0%': { opacity: 0, transform: 'translateY(14px)' }, '100%': { opacity: 1, transform: 'translateY(0)' } },
        fadeIn: { '0%': { opacity: 0 }, '100%': { opacity: 1 } },
        slideIn: { '0%': { opacity: 0, transform: 'translateX(-14px)' }, '100%': { opacity: 1, transform: 'translateX(0)' } },
      },
    },
  },
  plugins: [],
}
