/** @type {import('tailwindcss').Config} */
// Tokens from the owner's mockup (spec section 26).
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ground: "#F5F6F3",
        ink: "#14211C",
        muted: "#5B6B64", // 5.6:1 on white
        line: "#E2E6E2",
        "line-strong": "#C9D2CD",
        bubble: "#F0F3F1",
        accent: { DEFAULT: "#0E6B5E", dark: "#0A4F45", soft: "#E3F1EE" },
        sponsored: { DEFAULT: "#7A4F00", bg: "#FBF1DC" },
        danger: { DEFAULT: "#B42318", bg: "#FDECEA" },
        photo: { 1: "#CFE0DA", 2: "#D9E3EC", 3: "#E6DED0", 4: "#DCE6D4", 5: "#E2DCE6" },
      },
      fontFamily: {
        heading: ['"Bricolage Grotesque"', "system-ui", "sans-serif"],
        sans: ['"Plus Jakarta Sans"', "system-ui", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "monospace"],
      },
      minHeight: { tap: "44px" },
      minWidth: { tap: "44px" },
      keyframes: {
        flash: { "0%": { backgroundColor: "#E3F1EE" }, "100%": { backgroundColor: "transparent" } },
        blink: { "0%, 80%, 100%": { opacity: "0.25" }, "40%": { opacity: "1" } },
      },
      animation: {
        flash: "flash 2.4s ease-out",
        blink: "blink 1.2s infinite ease-in-out",
      },
    },
  },
  plugins: [],
};
