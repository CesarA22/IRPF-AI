import { ProvedorDeAnuncios } from "@/components/shell/anuncios";
import { Shell } from "@/components/shell/shell";

export default function LayoutDoApp({ children }: LayoutProps<"/">) {
  return (
    <ProvedorDeAnuncios>
      <Shell>{children}</Shell>
    </ProvedorDeAnuncios>
  );
}
