import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { Toaster } from "@/components/ui/toaster";
import { TooltipProvider } from "@/components/ui/tooltip";
import Resumo from "./pages/Resumo";
import Aplicacoes from "./pages/Aplicacoes";
import AplicacaoDetalhe from "./pages/AplicacaoDetalhe";
import Credenciais from "./pages/Credenciais";
import NovoDeploy from "./pages/NovoDeploy";
import AnaliseKubeForge from "./pages/AnaliseKubeForge";
import Preflight from "./pages/Preflight";
import Materializacao from "./pages/Materializacao";
import Pipelines from "./pages/Pipelines";
import GitOps from "./pages/GitOps";
import Ambientes from "./pages/Ambientes";
import Eventos from "./pages/Eventos";
import NotFound from "./pages/NotFound.tsx";

const queryClient = new QueryClient();

const App = () => (
  <QueryClientProvider client={queryClient}>
    <TooltipProvider>
      <Toaster />
      <Sonner />
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<Resumo />} />
          <Route path="/aplicacoes" element={<Aplicacoes />} />
          <Route path="/aplicacoes/:appId" element={<AplicacaoDetalhe />} />
          <Route path="/credenciais" element={<Credenciais />} />
          <Route path="/novo-deploy" element={<NovoDeploy />} />
          <Route path="/novo-deploy/analise" element={<AnaliseKubeForge />} />
          <Route path="/novo-deploy/preflight" element={<Preflight />} />
          <Route path="/novo-deploy/materializacao" element={<Materializacao />} />
          <Route path="/pipelines" element={<Pipelines />} />
          <Route path="/gitops" element={<GitOps />} />
          <Route path="/ambientes" element={<Ambientes />} />
          <Route path="/eventos" element={<Eventos />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </BrowserRouter>
    </TooltipProvider>
  </QueryClientProvider>
);

export default App;
