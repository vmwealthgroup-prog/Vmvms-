/** @type {import('next').NextConfig} */
const nextConfig = {
  async rewrites() {
    const backend = process.env.VM_VMS_API_ORIGIN || "http://127.0.0.1:8000";
    return [{ source: "/api/:path*", destination: backend + "/api/:path*" }];
  }
};

export default nextConfig;