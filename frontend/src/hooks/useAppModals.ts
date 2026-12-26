import { useState } from 'react'
import type { SelectedCanvasTarget } from '../types'

export function useAppModals() {
  const [createFormOpen, setCreateFormOpen] = useState(false)
  const [elementModalMode, setElementModalMode] = useState<'pick' | 'manage' | null>(null)
  const [deconstructModalOpen, setDeconstructModalOpen] = useState(false)
  const [designLibraryOpen, setDesignLibraryOpen] = useState(false)
  const [designLibraryMode, setDesignLibraryMode] = useState<'manage' | 'pick' | 'deconstruct_pick'>('manage')
  const [designLibraryUploadFile, setDesignLibraryUploadFile] = useState<File | null>(null)
  const [deconstructInitialRef, setDeconstructInitialRef] = useState<{
    source_hash: string
    image_url: string
    width: number
    height: number
    name: string
    design_asset_id: string
    design_version_id: string
    design_version_num: number
    version_label?: string
  } | null>(null)
  const [masterGoModalOpen, setMasterGoModalOpen] = useState(false)
  const [byokModalOpen, setByokModalOpen] = useState(false)
  const [byokFocusSection, setByokFocusSection] = useState<'mastergo' | null>(null)
  const [promptModalOpen, setPromptModalOpen] = useState(false)
  const [shortcutsModalOpen, setShortcutsModalOpen] = useState(false)
  const [importModalOpen, setImportModalOpen] = useState(false)
  const [htmlStudioOpen, setHtmlStudioOpen] = useState(false)
  const [sfsTargets, setSfsTargets] = useState<SelectedCanvasTarget[] | null>(null)

  const openDesignLibrary = (mode: typeof designLibraryMode, file: File | null = null) => {
    setDesignLibraryUploadFile(file)
    setDesignLibraryMode(mode)
    setDesignLibraryOpen(true)
  }

  const closeDesignLibrary = () => {
    setDesignLibraryOpen(false)
    setDesignLibraryUploadFile(null)
  }

  const openDeconstructPicker = () => {
    setDeconstructModalOpen(false)
    openDesignLibrary('deconstruct_pick')
  }

  const closeDeconstruct = () => {
    setDeconstructModalOpen(false)
    setDeconstructInitialRef(null)
  }

  const openMasterGoSettings = () => {
    setByokFocusSection('mastergo')
    setByokModalOpen(true)
  }

  const closeByok = () => {
    setByokModalOpen(false)
    setByokFocusSection(null)
  }

  return {
    createFormOpen, setCreateFormOpen,
    elementModalMode, setElementModalMode,
    deconstructModalOpen, setDeconstructModalOpen,
    designLibraryOpen, setDesignLibraryOpen,
    designLibraryMode,
    designLibraryUploadFile, setDesignLibraryUploadFile,
    deconstructInitialRef, setDeconstructInitialRef,
    masterGoModalOpen, setMasterGoModalOpen,
    byokModalOpen, setByokModalOpen,
    byokFocusSection,
    promptModalOpen, setPromptModalOpen,
    shortcutsModalOpen, setShortcutsModalOpen,
    importModalOpen, setImportModalOpen,
    htmlStudioOpen, setHtmlStudioOpen,
    sfsTargets, setSfsTargets,
    openDesignLibrary, closeDesignLibrary, openDeconstructPicker, closeDeconstruct,
    openMasterGoSettings, closeByok,
  }
}
