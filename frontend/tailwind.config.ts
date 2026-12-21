import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#070B14",
        panel: "#0D1422",
        line: "#1E2A3B",
        muted: "#8492A6",
        accent: "#65A8FF",
      },
      boxShadow: {
        glow: "0 0 36px rgba(59,130,246,.10)",
      },
    },
  },
  plugins: [],
};

export default config;