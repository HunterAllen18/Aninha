import os
import re
import uuid
from typing import List, Optional
from fastapi import FastAPI, HTTPException, Header, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "32500")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Configure SUPABASE_URL e SUPABASE_KEY nas variáveis de ambiente.")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

app = FastAPI(title="API Aninha Confecções")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ItemCarrinho(BaseModel):
    variante_id: int
    nome: str
    cor: str
    tam: str
    preco: float
    qtd: int


class PedidoCreate(BaseModel):
    cliente_nome: str
    cliente_cpf: Optional[str] = ""
    itens: List[ItemCarrinho]


class NovoProduto(BaseModel):
    nome: str
    tipo: str
    novidade: bool
    preco: float
    foto: str
    cor: str
    tam: str
    estoque: int


class AtualizarProduto(BaseModel):
    nome: str
    tipo: str
    novidade: bool
    preco: float
    foto: str


class AtualizarEstoque(BaseModel):
    estoque: int


def validar_cpf(cpf: str) -> bool:
    cpf = re.sub(r"\D", "", cpf)
    if len(cpf) != 11 or cpf == cpf[0] * 11:
        return False
    for i in range(9, 11):
        soma = sum(int(cpf[num]) * ((i + 1) - num) for num in range(0, i))
        digito = ((soma * 10) % 11) % 10
        if digito != int(cpf[i]):
            return False
    return True


def verificar_admin(x_admin_password: str = Header(None)):
    if x_admin_password != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="Senha de administrador incorreta.")


@app.get("/")
def health_check():
    return {"status": "online", "loja": "Aninha Confecções"}


@app.get("/produtos")
def listar_produtos():
    res = supabase.table("produtos").select("*, variantes(*)").order("id", desc=True).execute()
    return res.data


@app.post("/pedidos")
def criar_pedido(pedido: PedidoCreate):
    if not pedido.cliente_nome.strip():
        raise HTTPException(status_code=400, detail="Nome do cliente é obrigatório.")
    if pedido.cliente_cpf and not validar_cpf(pedido.cliente_cpf):
        raise HTTPException(status_code=400, detail="CPF inválido.")
    if not pedido.itens:
        raise HTTPException(status_code=400, detail="O carrinho está vazio.")

    total = sum(item.preco * item.qtd for item in pedido.itens)
    itens_dict = [item.model_dump() for item in pedido.itens]

    try:
        res = supabase.rpc("processar_pedido", {
            "p_cliente_nome": pedido.cliente_nome.upper().strip(),
            "p_cliente_cpf": re.sub(r"\D", "", pedido.cliente_cpf or ""),
            "p_itens": itens_dict,
            "p_total": total
        }).execute()
        return {"pedido_id": res.data, "total": total, "mensagem": "Pedido registrado com sucesso!"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/admin/upload-foto")
async def upload_foto(
    arquivo: UploadFile = File(...),
    x_admin_password: str = Header(None)
):
    verificar_admin(x_admin_password)

    if not arquivo.content_type or not arquivo.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Envie apenas arquivos de imagem (JPG, PNG, WEBP).")

    conteudo = await arquivo.read()
    if len(conteudo) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="A imagem deve ter no máximo 5 MB.")

    extensao = arquivo.filename.split(".")[-1].lower() if arquivo.filename and "." in arquivo.filename else "jpg"
    nome_arquivo = f"pecas/{uuid.uuid4().hex}.{extensao}"

    try:
        supabase.storage.from_("produtos").upload(
            path=nome_arquivo,
            file=conteudo,
            file_options={"content-type": arquivo.content_type, "upsert": "false"}
        )
        url_publica = supabase.storage.from_("produtos").get_public_url(nome_arquivo)
        return {"url": url_publica}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Falha no upload: {str(e)}")


@app.post("/admin/produtos")
def adicionar_produto(prod: NovoProduto, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)

    existente = supabase.table("produtos").select("id").eq("nome", prod.nome.upper().strip()).execute()

    if existente.data:
        produto_id = existente.data[0]["id"]
    else:
        novo_p = supabase.table("produtos").insert({
            "nome": prod.nome.upper().strip(),
            "tipo": prod.tipo.upper().strip(),
            "novidade": prod.novidade,
            "preco": prod.preco,
            "foto": prod.foto.strip()
        }).execute()
        produto_id = novo_p.data[0]["id"]

    supabase.table("variantes").insert({
        "produto_id": produto_id,
        "cor": prod.cor.upper().strip(),
        "tam": prod.tam.upper().strip(),
        "estoque": prod.estoque
    }).execute()

    return {"status": "Produto/Variante cadastrado com sucesso!"}


@app.put("/admin/produtos/{produto_id}")
def atualizar_produto(produto_id: int, dados: AtualizarProduto, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    res = supabase.table("produtos").update({
        "nome": dados.nome.upper().strip(),
        "tipo": dados.tipo.upper().strip(),
        "novidade": dados.novidade,
        "preco": dados.preco,
        "foto": dados.foto.strip()
    }).eq("id", produto_id).execute()

    if not res.data:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    return {"status": "Produto atualizado com sucesso!"}


@app.delete("/admin/produtos/{produto_id}")
def excluir_produto(produto_id: int, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    res = supabase.table("produtos").delete().eq("id", produto_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    return {"status": "Produto removido com sucesso!"}


@app.patch("/admin/variantes/{variante_id}")
def atualizar_estoque(variante_id: int, dados: AtualizarEstoque, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    supabase.table("variantes").update({"estoque": dados.estoque}).eq("id", variante_id).execute()
    return {"status": "Estoque atualizado"}


@app.delete("/admin/variantes/{variante_id}")
def excluir_variante(variante_id: int, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    supabase.table("variantes").delete().eq("id", variante_id).execute()
    return {"status": "Variante removida"}


@app.get("/admin/pedidos")
def listar_pedidos(x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    res = supabase.table("pedidos").select("*").order("criado_em", desc=True).limit(50).execute()
    return res.data