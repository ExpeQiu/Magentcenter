import type { DeviceBadge } from "@/components/fleet/device-badge";

export function DeviceBadgeIcon({ badge, className = "h-4 w-4" }: { badge: DeviceBadge; className?: string }) {
  const props = {
    viewBox: "0 0 16 16",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.5,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className,
    "aria-hidden": true,
  };
  if (badge === "cloud") {
    return (
      <svg {...props}>
        <path d="M5.2 12.2h6.1a2.3 2.3 0 0 0 .3-4.6 3.2 3.2 0 0 0-6.1-.8 2 2 0 0 0-.3 5.4z" />
      </svg>
    );
  }
  if (badge === "local") {
    return (
      <svg {...props}>
        <rect x="2.5" y="3" width="11" height="7.2" rx="1.2" />
        <path d="M8 10.2v2.2M5.6 12.6h4.8" />
      </svg>
    );
  }
  if (badge === "platform") {
    return (
      <svg {...props}>
        <circle cx="4.2" cy="4.4" r="1.4" />
        <circle cx="11.8" cy="4.4" r="1.4" />
        <circle cx="8" cy="11.6" r="1.4" />
        <path d="M5.4 5.2 7.1 10.3M10.6 5.2 8.9 10.3" />
      </svg>
    );
  }
  if (badge === "voice") {
    return (
      <svg {...props}>
        <rect x="6.1" y="2.2" width="3.8" height="6.4" rx="1.9" />
        <path d="M4.6 7.6a3.4 3.4 0 0 0 6.8 0M8 11.1v2.3" />
      </svg>
    );
  }
  return (
    <svg {...props}>
      <rect x="4" y="4" width="8" height="8" rx="1.4" />
      <path d="M6.2 4V2.4M9.8 4V2.4M6.2 14v-1.6M9.8 14v-1.6M4 6.2H2.4M4 9.8H2.4M14 6.2h-1.6M14 9.8h-1.6" />
    </svg>
  );
}
