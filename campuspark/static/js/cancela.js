// cancela.js
// Tela "Controle da Cancela" do operador:
//  1) mostra se a cancela física (ESP32) está online, consultando /api/acesso/cancela/status/;
//  2) liberação automática por reconhecimento facial: a câmera do navegador envia um quadro a
//     cada ~0,7 s para /api/biometria/reconhecer/ (só reconhece, não abre nada). Quando o MESMO
//     aluno aparece em 3 quadros seguidos, envia o quadro para /api/acesso/facial/, que reconhece
//     de novo no servidor, aplica as regras de acesso e abre a cancela.
//
// A câmera só funciona em contexto seguro: https:// ou http://localhost.

document.addEventListener("DOMContentLoaded", () => {
  iniciarStatusCancela();
  iniciarReconhecimentoAutomatico();
});

function iniciarStatusCancela() {
  const raiz = document.querySelector("[data-cancela-status]");
  if (!raiz) return;
  const indicador = raiz.querySelector("[data-cancela-indicador]");
  const detalhe = raiz.querySelector("[data-cancela-detalhe]");
  const url = raiz.dataset.urlStatus;

  async function atualizar() {
    try {
      const resp = await fetch(url, { credentials: "same-origin" });
      const dados = await resp.json();
      const online = resp.ok && dados.online;
      indicador.textContent = dados.modo === "simulado" ? "simulada (sem ESP)" : online ? "online" : "offline";
      indicador.classList.toggle("is-online", !!online);
      indicador.classList.toggle("is-offline", !online);
      if (online && dados.modo !== "simulado") {
        const partes = [`entrada: ${dados.entrada || "?"}`];
        if (dados.saida) partes.push(`saída: ${dados.saida}`);
        if (dados.rssi !== undefined) partes.push(`Wi-Fi: ${dados.rssi} dBm`);
        detalhe.textContent = partes.join(" · ");
      } else {
        detalhe.textContent = dados.erro || "";
      }
    } catch (e) {
      indicador.textContent = "sem resposta do servidor";
      indicador.classList.add("is-offline");
    }
  }

  atualizar();
  setInterval(atualizar, 15000);
}

function iniciarReconhecimentoAutomatico() {
  const raiz = document.querySelector("[data-facial-auto]");
  if (!raiz) return;

  const CONFIRMACOES = 3;      // quadros seguidos com o mesmo aluno antes de tentar o acesso
  const INTERVALO_MS = 700;    // entre um quadro e outro
  const ESPERA_MESMO_ALUNO_MS = 15000; // depois de uma tentativa, ignora o mesmo aluno por um tempo

  const csrf = raiz.querySelector("input[name=csrfmiddlewaretoken]").value;
  const urlReconhecer = raiz.dataset.urlReconhecer;
  const urlAcesso = raiz.dataset.urlAcesso;
  const video = raiz.querySelector("[data-facial-video]");
  const placeholder = raiz.querySelector("[data-facial-placeholder]");
  const status = raiz.querySelector("[data-facial-status]");
  const resultado = raiz.querySelector("[data-facial-resultado]");
  const log = raiz.querySelector("[data-facial-log]");
  const selSentido = raiz.querySelector("[data-facial-sentido]");
  const inputTag = raiz.querySelector("[data-facial-tag]");
  const btnIniciar = raiz.querySelector("[data-facial-iniciar]");
  const btnParar = raiz.querySelector("[data-facial-parar]");

  let stream = null;
  let rodando = false;
  let sequencia = { alunoId: null, quantidade: 0 };
  const ultimaTentativa = new Map(); // alunoId -> timestamp

  function mensagem(texto) {
    status.textContent = texto;
  }

  function registrarNoLog(texto, ok) {
    const item = document.createElement("li");
    const hora = new Date().toLocaleTimeString("pt-BR");
    item.textContent = `${hora} — ${texto}`;
    item.className = ok ? "is-ok" : "is-erro";
    log.prepend(item);
    while (log.children.length > 20) log.lastChild.remove();
  }

  function mostrarResultado(dados, ok) {
    resultado.hidden = false;
    resultado.className = ok ? "aviso aviso--sucesso" : "aviso aviso--erro";
    resultado.textContent = "";
    const titulo = document.createElement("strong");
    titulo.textContent = ok ? `ACESSO AUTORIZADO — ${dados.sentido === "SAIDA" ? "Saída" : "Entrada"}` : "ACESSO NEGADO";
    resultado.appendChild(titulo);
    const linha = document.createElement("div");
    const quem = dados.nome ? `${dados.nome} (matrícula ${dados.matricula})` : "";
    linha.textContent = ok ? `${quem} · placa ${dados.placa}` : `${quem}${quem ? ": " : ""}${dados.erro || "erro desconhecido"}`;
    resultado.appendChild(linha);
  }

  function quadroAtual() {
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  }

  async function enviar(url, campos) {
    const fd = new FormData();
    Object.entries(campos).forEach(([k, v]) => (v instanceof Blob ? fd.append(k, v, "quadro.jpg") : fd.append(k, v)));
    const resp = await fetch(url, {
      method: "POST",
      body: fd,
      credentials: "same-origin",
      headers: { "X-CSRFToken": csrf },
    });
    let dados = {};
    try {
      dados = await resp.json();
    } catch (e) {
      /* resposta sem JSON */
    }
    return { resp, dados };
  }

  async function tentarAcesso(quadro, aluno) {
    ultimaTentativa.set(aluno.aluno_id, Date.now());
    sequencia = { alunoId: null, quantidade: 0 };
    mensagem(`Validando acesso de ${aluno.nome}...`);

    const { resp, dados } = await enviar(urlAcesso, {
      imagem: quadro,
      sentido: selSentido.value,
      tag_rfid: inputTag.value.trim(),
    });

    if (resp.status === 200 && dados.reconhecido === false) {
      mensagem("O rosto saiu do quadro antes da validação. Tentando de novo...");
      ultimaTentativa.delete(aluno.aluno_id);
      return;
    }
    const ok = !!dados.autorizado;
    mostrarResultado(dados, ok);
    registrarNoLog(
      ok ? `${dados.nome}: ${dados.sentido === "SAIDA" ? "saída" : "entrada"} liberada (${dados.placa})`
         : `${dados.nome || "?"}: ${dados.erro || `erro ${resp.status}`}`,
      ok
    );
    mensagem(ok ? "Cancela aberta. Aguardando o próximo motorista..." : "Acesso negado. Aguardando...");
    if (ok) inputTag.value = "";
  }

  async function passo() {
    if (!video.videoWidth) return;
    const quadro = await quadroAtual();
    if (!quadro) return;

    const { resp, dados } = await enviar(urlReconhecer, { imagem: quadro });
    if (resp.status === 401 || resp.status === 403) {
      parar();
      mensagem("Sessão expirada ou sem permissão. Faça login de novo como operador.");
      return;
    }
    if (!resp.ok) {
      mensagem(dados.erro ? `Erro: ${dados.erro}` : `Erro do servidor (${resp.status}).`);
      return;
    }
    if (!dados.reconhecido) {
      sequencia = { alunoId: null, quantidade: 0 };
      mensagem(`Procurando rosto cadastrado... (semelhança ${Number(dados.score || 0).toFixed(2)})`);
      return;
    }

    const desde = ultimaTentativa.get(dados.aluno_id);
    if (desde && Date.now() - desde < ESPERA_MESMO_ALUNO_MS) {
      mensagem(`${dados.nome} já foi processado agora há pouco. Aguardando o próximo motorista...`);
      return;
    }

    if (sequencia.alunoId === dados.aluno_id) sequencia.quantidade += 1;
    else sequencia = { alunoId: dados.aluno_id, quantidade: 1 };

    mensagem(`Rosto: ${dados.nome} (${sequencia.quantidade}/${CONFIRMACOES}) — fique parado...`);
    if (sequencia.quantidade >= CONFIRMACOES) await tentarAcesso(quadro, dados);
  }

  async function ciclo() {
    if (!rodando) return;
    try {
      await passo();
    } catch (e) {
      mensagem("Falha de comunicação com o servidor. Tentando de novo...");
    }
    if (rodando) setTimeout(ciclo, INTERVALO_MS);
  }

  async function iniciar() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      mensagem("O navegador não liberou a câmera. Acesse por http://localhost:8000 ou https://.");
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 } },
        audio: false,
      });
    } catch (e) {
      mensagem("Não foi possível acessar a câmera (permissão negada ou câmera em uso).");
      return;
    }
    video.srcObject = stream;
    video.hidden = false;
    placeholder.hidden = true;
    btnIniciar.hidden = true;
    btnParar.hidden = false;
    rodando = true;
    mensagem("Câmera ligada. Procurando rosto...");
    ciclo();
  }

  function parar() {
    rodando = false;
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    video.srcObject = null;
    video.hidden = true;
    placeholder.hidden = false;
    btnIniciar.hidden = false;
    btnParar.hidden = true;
    sequencia = { alunoId: null, quantidade: 0 };
  }

  btnIniciar.addEventListener("click", iniciar);
  btnParar.addEventListener("click", () => {
    parar();
    mensagem("Reconhecimento parado.");
  });
  window.addEventListener("pagehide", parar);
}
