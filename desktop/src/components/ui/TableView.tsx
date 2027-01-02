import type { ReactNode } from "react";

interface Props {
  children: ReactNode;
  empty?: ReactNode;
  isEmpty?: boolean;
}

export function TableView({ children, empty, isEmpty }: Props) {
  return <div className="rl-table-view">{isEmpty ? empty : children}</div>;
}
