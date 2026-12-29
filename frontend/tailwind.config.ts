// HMS-R033: the shades used for text, darkened in one place (index.css) so that small text passes WCAG AA
// on white, on the page tint and on the pale badges. Borders and backgrounds keep Tailwind's own shades.
const text = (name) => `rgb(var(--text-${name}) / <alpha-value>)`
const shades = (name, ...steps) => Object.fromEntries(steps.map(step => [step, text(name)]))

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['class'],
  content: [
    './index.html',
    './src/**/*.{ts,tsx}',
  ],
  theme: {
    extend: {
      colors: {
        border: 'hsl(var(--border))',
        input: 'hsl(var(--input))',
        ring: 'hsl(var(--ring))',
        background: 'hsl(var(--background))',
        foreground: 'hsl(var(--foreground))',
        primary: {
          DEFAULT: 'hsl(var(--primary))',
          foreground: 'hsl(var(--primary-foreground))',
          tint: 'hsl(var(--primary-tint))',
          strong: 'hsl(var(--primary-strong))',
        },
        secondary: {
          DEFAULT: 'hsl(var(--secondary))',
          foreground: 'hsl(var(--secondary-foreground))',
        },
        destructive: {
          DEFAULT: 'hsl(var(--destructive))',
          foreground: 'hsl(var(--destructive-foreground))',
        },
        muted: {
          DEFAULT: 'hsl(var(--muted))',
          foreground: 'hsl(var(--muted-foreground))',
        },
        accent: {
          DEFAULT: 'hsl(var(--accent))',
          foreground: 'hsl(var(--accent-foreground))',
        },
        card: {
          DEFAULT: 'hsl(var(--card))',
          foreground: 'hsl(var(--card-foreground))',
        },
      },
      textColor: {
        gray: { ...shades('faint', 300, 400), ...shades('quiet', 500) },
        slate: { ...shades('faint', 300, 400), ...shades('quiet', 500) },
        red: shades('red', 400, 500, 600),
        rose: shades('red', 400, 500, 600),
        amber: shades('amber', 400, 500, 600),
        yellow: shades('yellow', 400, 500, 600),
        orange: shades('orange', 400, 500, 600),
        green: shades('green', 400, 500, 600),
        emerald: shades('green', 400, 500, 600),
        blue: shades('blue', 400, 500, 600),
      },
      // White text sits on these: buttons need the darker shade.
      backgroundColor: {
        amber: { 600: '#b45309', 700: '#92400e' },
        green: { 600: '#15803d', 700: '#166534' },
        emerald: { 600: '#047857', 700: '#065f46' },
      },
      borderRadius: {
        lg: 'var(--radius)',
        md: 'calc(var(--radius) - 2px)',
        sm: 'calc(var(--radius) - 4px)',
      },
    },
  },
  plugins: [],
}
