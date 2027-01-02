interface Props {
  size?: number;
  title?: string;
  className?: string;
}

const LOOP_PATH =
  "M18 3H8L3 8v14l5 5h10v-5H10.5L8 19.5v-9L10.5 8H18V3Zm-2 5h-4.2L10 10.2v7.6L11.8 20H16v-5h-2.2l-.6-.6v-4.8l.6-.6H16V8ZM14 29h10l5-5V10l-5-5H14v5h7.5L24 12.5v9L21.5 24H14v5Zm2-5h4.2L22 21.8v-7.6L20.2 12H16v5h2.2l.6.6v4.8l-.6.6H16v5Z";

export function ResearchLoopMark({ size = 20, title, className }: Props) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined}
    >
      {title ? <title>{title}</title> : null}
      <rect width="32" height="32" rx="10" fill="currentColor" />
      <g transform="translate(5.5 5.5) scale(0.656)">
        <path fill="#ffffff" fillRule="evenodd" d={LOOP_PATH} />
      </g>
    </svg>
  );
}
