import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { ClerkProvider } from "@clerk/nextjs";
import PrivacyFooter from "@/components/PrivacyFooter";
import PwaRuntime from "@/components/PwaRuntime";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "AXS — Control de Acceso",
  description: "Sistema de control de acceso para condominios",
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, title: "AXS", statusBarStyle: "default" },
};

export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#8B2CFF" };

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <ClerkProvider>
      <html
        lang="es"
        className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
      >
        <body className="min-h-full flex flex-col">
          <PwaRuntime>
            {children}
            <PrivacyFooter />
          </PwaRuntime>
        </body>
      </html>
    </ClerkProvider>
  );
}

