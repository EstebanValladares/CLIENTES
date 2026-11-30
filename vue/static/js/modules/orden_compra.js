/**
 * Módulo JavaScript Modular: Orden de Compra (EK10 / Aryve)
 * Archivo: vue/static/js/modules/orden_compra.js
 */
(function() {
  window.createOrdenCompraModule = function(Vue) {
    const { ref, watch } = Vue;

    const STORAGE_KEY = 'ek10_oc_form_v1';
    const crearFormInicial = () => {
      try {
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved) {
          const parsed = JSON.parse(saved);
          return {
            centro_costo: parsed.centro_costo || '',
            compania: parsed.compania || '',
            contratacion: parsed.contratacion || '',
            proveedor: parsed.proveedor || '',
            tipo_documento: parsed.tipo_documento !== undefined ? parsed.tipo_documento : 'Orden de Compra',
            solicitante: parsed.solicitante || '',
            comercializadora: parsed.comercializadora !== undefined ? Boolean(parsed.comercializadora) : true,
            guardar_nube: parsed.guardar_nube !== undefined ? Boolean(parsed.guardar_nube) : true,
            folio_requisicion: parsed.folio_requisicion || '',
            insumos: Array.isArray(parsed.insumos) && parsed.insumos.length > 0
              ? parsed.insumos
              : [{ insumo: '', cantidad: '' }]
          };
        }
      } catch (_) {}
      return {
        centro_costo: '',
        compania: '',
        contratacion: '',
        proveedor: '',
        tipo_documento: 'Orden de Compra',
        solicitante: '',
        comercializadora: true,
        guardar_nube: true,
        folio_requisicion: '',
        insumos: [{ insumo: '', cantidad: '' }]
      };
    };

    const ocForm = ref(crearFormInicial());
    watch(
      ocForm,
      (val) => {
        try {
          localStorage.setItem(STORAGE_KEY, JSON.stringify(val));
        } catch (_) {}
      },
      { deep: true }
    );

    const ocBotEjecutando = ref(false);
    const ocBotEstado = ref('LISTO');
    const ocBotMensaje = ref('');
    const ocBotError = ref('');

    let pollTimer = null;

    const detenerPollingOc = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const cargarEstadoOrdenCompra = async () => {
      try {
        const res = await fetch('/api/orden-compra/estado');
        const data = await res.json();
        if (!res.ok || !data.ok) return;
        ocBotEjecutando.value = Boolean(data.ejecutando);
        ocBotEstado.value = data.estado || 'LISTO';
        ocBotMensaje.value = data.mensaje || '';
        if (data.estado === 'ERROR') {
          ocBotError.value = data.mensaje || 'Error en el bot de Orden de Compra';
        }
        if (!data.ejecutando) {
          detenerPollingOc();
        }
      } catch (_) {}
    };

    const agregarInsumoOcForm = () => {
      ocForm.value.insumos.push({ insumo: '', cantidad: '' });
    };

    const quitarInsumoOcForm = (idx) => {
      if (ocForm.value.insumos.length > 1) {
        ocForm.value.insumos.splice(idx, 1);
      } else {
        ocForm.value.insumos[0] = { insumo: '', cantidad: '' };
      }
    };

    const limpiarOcForm = () => {
      ocForm.value = {
        centro_costo: '',
        compania: '',
        contratacion: '',
        proveedor: '',
        tipo_documento: 'Orden de Compra',
        solicitante: '',
        comercializadora: true,
        guardar_nube: true,
        folio_requisicion: '',
        insumos: [{ insumo: '', cantidad: '' }]
      };
      ocBotError.value = '';
      ocBotMensaje.value = '';
    };

    const abrirAgregarOcDesdeRequisicion = async () => {
      ocBotError.value = '';
      ocBotEjecutando.value = true;
      ocBotEstado.value = 'EJECUTANDO';
      ocBotMensaje.value = 'Abriendo navegador en Órdenes de Compra...';

      try {
        const res = await fetch('/api/orden-compra/abrir-desde-requisicion', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(ocForm.value)
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          throw new Error(data.detail || data.mensaje || 'No se pudo iniciar el navegador');
        }
        detenerPollingOc();
        pollTimer = setInterval(cargarEstadoOrdenCompra, 1200);
        setTimeout(cargarEstadoOrdenCompra, 400);
      } catch (err) {
        ocBotEjecutando.value = false;
        ocBotEstado.value = 'ERROR';
        ocBotError.value = err.message || 'Error al abrir el navegador';
      }
    };

    return {
      ocForm,
      ocBotEjecutando,
      ocBotEstado,
      ocBotMensaje,
      ocBotError,
      agregarInsumoOcForm,
      quitarInsumoOcForm,
      limpiarOcForm,
      cargarEstadoOrdenCompra,
      abrirAgregarOcDesdeRequisicion
    };
  };
})();
