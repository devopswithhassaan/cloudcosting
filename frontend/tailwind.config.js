/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#0B1220",
        panel: "#111827",
        line: "#334155",
        cyan: "#10B981",
      },
      boxShadow: {
        glow: "0 16px 40px rgba(0, 0, 0, 0.18)",
      },
    },
  },
  plugins: [],
};
