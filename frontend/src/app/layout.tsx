import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "VM-VMS 1.0 | Volatility Momentum Scanner",
  description: "VM-VMS research and paper-trading dashboard",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}