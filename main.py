import os
import re
import uuid
from typing import List, Optional
import httpx
from fastapi import FastAPI, HTTPException, Header, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
SUPABASE_KEY = (os.getenv("SUPABASE_KEY") or "").strip()
ADMIN_PASSWORD = (os.getenv("ADMIN_PASSWORD") or "32500").strip()

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Configure SUPABASE_URL e SUPABASE_KEY nas variáveis de ambiente.")

REST_URL = f"{SUPABASE_URL}/rest/v1"
STORAGE_URL = f"{SUPABASE_URL}/storage/v1"

def sb_headers(extra: Optional[dict] = None) -> dict:
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }
    if extra:
        headers.update(extra)
    return headers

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
    with httpx.Client(timeout=15.0) as client:
        res = client.get(
            f"{REST_URL}/produtos",
            params={"select": "*,variantes(*)", "order": "id.desc"},
            headers=sb_headers(),
        )
    if res.status_code >= 400:
        raise HTTPException(status_code=res.status_code, detail=res.text)
    return res.json()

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

    with httpx.Client(timeout=15.0) as client:
        res = client.post(
            f"{REST_URL}/rpc/processar_pedido",
            headers=sb_headers(),
            json={
                "p_cliente_nome": pedido.cliente_nome.upper().strip(),
                "p_cliente_cpf": re.sub(r"\D", "", pedido.cliente_cpf or ""),
                "p_itens": itens_dict,
                "p_total": total,
            },
        )

    if res.status_code >= 400:
        raise HTTPException(status_code=400, detail=res.text)

    return {"pedido_id": res.json(), "total": total, "mensagem": "Pedido registrado com sucesso!"}

@app.post("/admin/upload-foto")
async def upload_foto(
    arquivo: UploadFile = File(...),
    x_admin_password: str = Header(None),
):
    verificar_admin(x_admin_password)

    if not arquivo.content_type or not arquivo.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Envie apenas arquivos de imagem.")

    conteudo = await arquivo.read()
    if len(conteudo) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="A imagem deve ter no máximo 5 MB.")

    extensao = arquivo.filename.split(".")[-1].lower() if arquivo.filename and "." in arquivo.filename else "jpg"
    caminho_objeto = f"pecas/{uuid.uuid4().hex}.{extensao}"

    headers_upload = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": arquivo.content_type,
        "x-upsert": "false",
    }

    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            f"{STORAGE_URL}/object/produtos/{caminho_objeto}",
            headers=headers_upload,
            content=conteudo,
        )

    if res.status_code >= 400:
        raise HTTPException(status_code=500, detail=f"Falha no upload: {res.text}")

    url_publica = f"{STORAGE_URL}/object/public/produtos/{caminho_objeto}"
    return {"url": url_publica}

@app.post("/admin/produtos")
def adicionar_produto(prod: NovoProduto, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    nome_limpo = prod.nome.upper().strip()

    with httpx.Client(timeout=15.0) as client:
        busca = client.get(
            f"{REST_URL}/produtos",
            params={"select": "id", "nome": f"eq.{nome_limpo}"},
            headers=sb_headers(),
        )
        if busca.status_code >= 400:
            raise HTTPException(status_code=busca.status_code, detail=busca.text)

        existentes = busca.json()
        if existentes:
            produto_id = existentes[0]["id"]
        else:
            criado = client.post(
                f"{REST_URL}/produtos",
                headers=sb_headers({"Prefer": "return=representation"}),
                json={
                    "nome": nome_limpo,
                    "tipo": prod.tipo.upper().strip(),
                    "novidade": prod.novidade,
                    "preco": prod.preco,
                    "foto": prod.foto.strip(),
                },
            )
            if criado.status_code >= 400:
                raise HTTPException(status_code=criado.status_code, detail=criado.text)
            produto_id = criado.json()[0]["id"]

        var_res = client.post(
            f"{REST_URL}/variantes",
            headers=sb_headers({"Prefer": "return=representation"}),
            json={
                "produto_id": produto_id,
                "cor": prod.cor.upper().strip(),
                "tam": prod.tam.upper().strip(),
                "estoque": prod.estoque,
            },
        )
        if var_res.status_code >= 400:
            raise HTTPException(status_code=var_res.status_code, detail=var_res.text)

    return {"status": "Produto/Variante cadastrado com sucesso!"}

@app.put("/admin/produtos/{produto_id}")
def atualizar_produto(produto_id: int, dados: AtualizarProduto, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    with httpx.Client(timeout=15.0) as client:
        res = client.patch(
            f"{REST_URL}/produtos",
            params={"id": f"eq.{produto_id}"},
            headers=sb_headers({"Prefer": "return=representation"}),
            json={
                "nome": dados.nome.upper().strip(),
                "tipo": dados.tipo.upper().strip(),
                "novidade": dados.novidade,
                "preco": dados.preco,
                "foto": dados.foto.strip(),
            },
        )
    if res.status_code >= 400:
        raise HTTPException(status_code=res.status_code, detail=res.text)
    if not res.json():
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    return {"status": "Produto atualizado com sucesso!"}

@app.delete("/admin/produtos/{produto_id}")
def excluir_produto(produto_id: int, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    with httpx.Client(timeout=15.0) as client:
        res = client.delete(
            f"{REST_URL}/produtos",
            params={"id": f"eq.{produto_id}"},
            headers=sb_headers({"Prefer": "return=representation"}),
        )
    if res.status_code >= 400:
        raise HTTPException(status_code=res.status_code, detail=res.text)
    if not res.json():
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    return {"status": "Produto removido com sucesso!"}

@app.patch("/admin/variantes/{variante_id}")
def atualizar_estoque(variante_id: int, dados: AtualizarEstoque, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    with httpx.Client(timeout=15.0) as client:
        res = client.patch(
            f"{REST_URL}/variantes",
            params={"id": f"eq.{variante_id}"},
            headers=sb_headers({"Prefer": "return=representation"}),
            json={"estoque": dados.estoque},
        )
    if res.status_code >= 400:
        raise HTTPException(status_code=res.status_code, detail=res.text)
    return {"status": "Estoque atualizado"}

@app.delete("/admin/variantes/{variante_id}")
def excluir_variante(variante_id: int, x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    with httpx.Client(timeout=15.0) as client:
        res = client.delete(
            f"{REST_URL}/variantes",
            params={"id": f"eq.{variante_id}"},
            headers=sb_headers({"Prefer": "return=representation"}),
        )
    if res.status_code >= 400:
        raise HTTPException(status_code=res.status_code, detail=res.text)
    return {"status": "Variante removida"}

@app.get("/admin/pedidos")
def listar_pedidos(x_admin_password: str = Header(None)):
    verificar_admin(x_admin_password)
    with httpx.Client(timeout=15.0) as client:
        res = client.get(
            f"{REST_URL}/pedidos",
            params={"select": "*", "order": "criado_em.desc", "limit": "50"},
            headers=sb_headers(),
        )
    if res.status_code >= 400:
        raise HTTPException(status_code=res.status_code, detail=res.text)
    return res.json()
