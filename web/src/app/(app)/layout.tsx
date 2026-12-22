import { Shell } from "@/components/shell/shell";

export default function LayoutDoApp({ children }: LayoutProps<"/">) {
  return <Shell>{children}</Shell>;
}
