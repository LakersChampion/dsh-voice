/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{vue,js}'],
  theme: {
    extend: {
      colors: {
        ink: {
          950: '#08080a',
          900: '#0b0b0e',
          850: '#101014',
          800: '#16161b',
          700: '#1f1f26',
          600: '#2a2a33'
        }
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '"Segoe UI"', '"Microsoft YaHei"', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'Consolas', 'monospace']
      },
      borderRadius: {
        xl: '0.9rem',
        '2xl': '1.15rem'
      }
    }
  },
  plugins: []
}
