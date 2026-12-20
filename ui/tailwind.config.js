/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'sans-serif'],
        display: ['"Plus Jakarta Sans"', 'Inter', 'system-ui', 'sans-serif'],
      },
      colors: {
        canvas: '#f4f5f7',
        ink: '#1c1c28',
        muted: '#686b78',
        line: '#e9ecf1',
        swiggy: {
          50: '#fff5ec',
          100: '#ffe6cf',
          200: '#ffcb9c',
          400: '#ff963f',
          500: '#fc8019',
          600: '#e86c06',
          700: '#bf5500',
        },
        instamart: {
          50: '#eaf7f2',
          100: '#cbeddf',
          500: '#109c72',
          600: '#0b7f5d',
          700: '#086349',
        },
      },
      boxShadow: {
        card: '0 1px 2px rgba(28,28,40,0.04), 0 6px 20px rgba(28,28,40,0.04)',
        cardHover: '0 4px 12px rgba(28,28,40,0.06), 0 12px 28px rgba(28,28,40,0.06)',
        bar: '0 -8px 24px rgba(28,28,40,0.08)',
        glow: '0 6px 18px rgba(252,128,25,0.28)',
      },
    },
  },
  plugins: [],
}
